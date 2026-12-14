"""Command-line calculator that adds two numbers."""

import argparse


def parse_number(value):
    """Parse a string as an int or a float.

    Raises argparse.ArgumentTypeError for values that are not numbers.
    """
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "invalid number: {!r}".format(value)
        )


def add(a, b):
    """Return the sum of a and b."""
    return a + b


def main(argv=None):
    """Parse command-line arguments and print the sum of the two numbers."""
    parser = argparse.ArgumentParser(
        prog="calculator",
        description="A CLI calculator that adds two numbers.",
    )
    parser.add_argument("x", type=parse_number, help="first number")
    parser.add_argument("y", type=parse_number, help="second number")
    args = parser.parse_args(argv)
    print(add(args.x, args.y))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
