"""Call the running VoltValue API from a terminal to complete one appraisal."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload a PDF and run the complete VoltValue appraisal pipeline")
    parser.add_argument("pdf", type=Path, help="Diagnostic PDF")
    parser.add_argument("--base-value-inr", type=int, required=True, help="Vehicle market value before battery adjustment")
    parser.add_argument("--label", default=None)
    parser.add_argument("--kind", choices=["diagnostic", "service_history", "other"], default="diagnostic")
    parser.add_argument("--api", default="http://localhost:8000")
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error(f"PDF not found: {args.pdf}")
    try:
        with args.pdf.open("rb") as stream:
            response = httpx.post(
                f"{args.api.rstrip('/')}/appraise",
                data={"kind": args.kind, "base_value_inr": str(args.base_value_inr), **({"label": args.label} if args.label else {})},
                files={"file": (args.pdf.name, stream, "application/pdf")}, timeout=180.0,
            )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        print(f"API error {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"Could not reach VoltValue API: {exc}", file=sys.stderr)
        return 1
    result = response.json()
    print(json.dumps(result, indent=2))
    print(f"\nSaved appraisal ID: {result['appraisal_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
