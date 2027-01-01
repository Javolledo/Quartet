"""Command line for one fabric source."""
import argparse
from pathlib import Path
from . import compile_file, FabricError


def main():
    parser = argparse.ArgumentParser(description="Compile one line unit to 39 hexadecimal words.")
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", "--out", type=Path, help="file for the words. Without it they are not written")
    parser.add_argument("--prove", action="store_true", help="prove equivalence to the enabled chip block")
    parser.add_argument("--spoil", action="store_true", help="also require rejection of a one-bit error")
    parser.add_argument("--report", action="store_true", help="show placement and counter use")
    args = parser.parse_args()
    try:
        if args.out and args.out.resolve() == args.source.resolve():
            parser.error("choose a different file for the output")
        image = compile_file(args.source, prove=args.prove, spoil=args.spoil)
        if args.out:
            args.out.write_text("".join(f"{w:04x}\n" for w in image.words))
    except (FabricError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    if args.report:
        print(image.report)
    if args.prove or args.spoil:
        print("Proved equivalent" + (", spoiled configuration rejected" if args.spoil else ""))


if __name__ == "__main__":
    main()
