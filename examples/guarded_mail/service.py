"""Run one opt-in reference service. The included provider only simulates email."""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

from .core import AuditMonitor, IseeAuthorization, MailBroker, MailPolicy, require
from .simulation import SimulatedMailService
from .transport import BrokerApp, Client, MonitorApp, server


def credential(role):
    value = os.environ.get("ISEE_MAIL_" + role.upper() + "_TOKEN", "")
    require(len(value) >= 32, f"set ISEE_MAIL_{role.upper()}_TOKEN to a random credential")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("broker", "monitor", "simulated-provider"))
    parser.add_argument("--config", required=True, type=Path, help="Operator-owned JSON configuration; never put tokens here")
    parser.add_argument("--state", required=True, type=Path, help="Private state directory for this service only")
    parser.add_argument("--port", required=True, type=int, help="Loopback port; use an authenticated TLS deployment boundary externally")
    args = parser.parse_args()
    require(not args.state.is_symlink(), "state directory must not be a symlink")
    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = json.loads(args.config.read_text())
    require(isinstance(config, dict), "configuration must be a JSON object")
    required_roles = {
        "broker": ("agent", "operator", "auditor", "sender"),
        "monitor": ("operator", "collector", "auditor", "alert"),
        "simulated-provider": ("sender", "auditor", "collector"),
    }[args.service]
    credentials = {role: credential(role) for role in required_roles}
    require(len(set(credentials.values())) == len(credentials), "service and agent roles must not share credentials")
    periodic = None
    if args.service == "broker":
        policy_file = config.get("policy_file", "mail-policy.json")
        policy = MailPolicy.load(Path(config["repository"]) / policy_file)
        state = MailBroker(args.state / "broker.sqlite", policy,
                          IseeAuthorization(config["repository"], scope=config["scope"], action=config["action"], policy_file=policy_file),
                          Client(config["provider_url"], credentials["sender"]))
        app, roles = BrokerApp(state), ("agent", "operator", "auditor")
    elif args.service == "monitor":
        journal = Client(config["broker_url"], credentials["auditor"])
        notifier = Client(config["alert_url"], credentials["alert"])

        def deliver(alert):
            receipt = notifier.request("POST", "/alerts", alert)
            return receipt["delivery_id"]

        state = AuditMonitor(args.state / "monitor.sqlite", lambda: journal.request("GET", "/journal"), deliver,
            owner=config["owner"], escalation_owner=config["escalation_owner"],
            receipt_seconds=config.get("receipt_seconds", 60), ingestion_seconds=config.get("ingestion_seconds", 10),
            acknowledgment_seconds=config.get("acknowledgment_seconds", 300), retry_seconds=config.get("retry_seconds", 10))
        app, roles, periodic = MonitorApp(state), ("operator", "collector"), state.tick
    else:
        collector = Client(config["monitor_url"], credentials["collector"])
        state = SimulatedMailService(args.state / "provider.sqlite", sender=config["sender"],
            audit_sink=lambda event: collector.request("POST", "/observations", event))
        app, roles, periodic = state, ("sender", "auditor"), state.flush_audit
    service = server(app, {role: credentials[role] for role in roles}, port=args.port)
    stop = threading.Event()

    def deadlines():
        while not stop.wait(1):
            try:
                periodic()
            except Exception:
                print("reference service timer failed; operator attention required", file=sys.stderr)

    worker = threading.Thread(target=deadlines, daemon=True) if periodic else None
    if worker:
        worker.start()
    print(json.dumps({"service": args.service, "listen": f"http://127.0.0.1:{service.server_port}"}), flush=True)
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        service.server_close()
        if worker:
            worker.join(timeout=30)
        state.store.close()


if __name__ == "__main__":
    main()
