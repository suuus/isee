"""Read-only inspection commands for opt-in consumer verification."""

from pathlib import Path

from . import cli
from .consumer_contracts import Authority, load
from .consumer_runtime import Artifacts, Controller
from .consumer_store import VerificationError, verify_export


def command(args):
    try:
        if args.command == "consumer-verify-ledger":
            result = verify_export(cli.read_json(Path(args.export)), args.checkpoint)
            return result
        root = Path(args.repository).resolve()
        validated = load(root, args.contract)
        authority = Authority(root, args.action, validated["contract"]["scope"])
        controller = Controller(args.database, validated, authority, {}, Artifacts(args.artifact_root, readonly=True), readonly=True)
        try:
            result = controller.status({"role": "observer", "subject": validated["contract"]["observer_refs"][0]},
                                       epoch=args.epoch, phase=args.phase, as_of=args.as_of)
            if args.require_active:
                result["passed"] = bool(result["consumers"]) and all(row["verification_ready"] for row in result["consumers"])
            return result
        finally:
            controller.store.close()
    except (VerificationError, OSError, KeyError, TypeError) as exc:
        raise cli.IseeError(str(exc)) from exc
