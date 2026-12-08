"""Changed code lines on this branch against main: the PR size that counts.

    make loc

Counts lines added and removed in .py files (src and tests), uncommitted
changes and new files included. Blank lines, comments and docstrings don't
count, nor do docs or config: explanation shouldn't make a PR "too big".
Python's own tokenizer decides what a comment or docstring is.
"""

import io
import subprocess
import tokenize
from pathlib import Path

BASE_BRANCH = "main"
LIMIT = 200  # changed code lines per PR, by agreement

# Tokens that are never code: comments and line ends inside brackets.
NOT_CODE = (tokenize.COMMENT, tokenize.NL, tokenize.ENDMARKER)
# Tokens that end or start a statement; a string right after one is a docstring.
STATEMENT_BOUNDARY = (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)


def code_line_numbers(source: str) -> set[int]:
    r"""Line numbers (from 1) that hold code, not blanks, comments or docstrings.

    Parameters
    ----------
    source
        A whole Python file.

    Returns
    -------
    set of int
        The numbers of its code lines; a statement over several lines
        counts every line.

    Examples
    --------
    >>> sorted(code_line_numbers("'A docstring.'\n\n# a comment\nx = 1  # one\n"))
    [4]
    """
    lines: set[int] = set()
    previous: tokenize.TokenInfo | None = None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in NOT_CODE:
            continue
        is_docstring = token.type == tokenize.STRING and (
            previous is None or previous.type in STATEMENT_BOUNDARY
        )
        if token.type not in STATEMENT_BOUNDARY and not is_docstring:
            lines.update(range(token.start[0], token.end[0] + 1))
        previous = token
    return lines


def git(*args: str) -> str:
    """Output of a git command.

    Parameters
    ----------
    *args
        The git arguments, e.g. "diff", "--name-only", base.

    Returns
    -------
    str
        What git printed.

    Raises
    ------
    subprocess.CalledProcessError
        If git fails (e.g. not a git repository, unknown branch).
    """
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def old_source(base: str, path: str) -> str:
    """The file as it was at base.

    Parameters
    ----------
    base
        The commit to compare with (where the branch left main).
    path
        The file, relative to the repository root.

    Returns
    -------
    str
        Its text at base; empty if it didn't exist there (added on the branch).
    """
    shown = subprocess.run(["git", "show", f"{base}:{path}"], capture_output=True, text=True)
    return shown.stdout if shown.returncode == 0 else ""


def changed_line_numbers(base: str, path: str) -> tuple[set[int], set[int]]:
    """Lines removed and added in one file since base.

    Parameters
    ----------
    base
        The commit to compare with.
    path
        The file, relative to the repository root.

    Returns
    -------
    tuple of (set of int, set of int)
        Removed lines (numbered as in base) and added lines (numbered as
        on disk now).
    """
    removed: set[int] = set()
    added: set[int] = set()
    for line in git("diff", "-U0", base, "--", path).splitlines():
        if line.startswith("@@"):  # @@ -start,count +start,count @@
            old, new = line.split()[1:3]
            removed |= hunk_lines(old)
            added |= hunk_lines(new)
    return removed, added


def hunk_lines(span: str) -> set[int]:
    """The line numbers of a hunk header part such as "-12,3" or "+7".

    Parameters
    ----------
    span
        One side of a git diff hunk header: sign, first line, and an
        optional count (missing means 1).

    Returns
    -------
    set of int
        The lines it covers; empty for a count of 0 (nothing on that side).

    Examples
    --------
    >>> sorted(hunk_lines("+7,3")), hunk_lines("-4,0"), hunk_lines("+5")
    ([7, 8, 9], set(), {5})
    """
    start, _, count = span[1:].partition(",")
    first, n = int(start), int(count) if count else 1
    return set(range(first, first + n))


def main() -> None:
    """Print changed code lines per file and in total."""
    base = git("merge-base", BASE_BRANCH, "HEAD").strip()
    tracked = git("diff", "--name-only", base).split()
    untracked = git("ls-files", "--others", "--exclude-standard").split()
    total = 0
    for path in sorted({p for p in tracked + untracked if p.endswith(".py")}):
        new = Path(path).read_text() if Path(path).exists() else ""
        old = old_source(base, path)
        if path in untracked:
            count = len(code_line_numbers(new))
        else:
            removed, added = changed_line_numbers(base, path)
            count = len(removed & code_line_numbers(old)) + len(added & code_line_numbers(new))
        if count:
            print(f"{count:5d}  {path}")
        total += count
    # The whole diff, for reference: tracked changes plus new files' lines.
    all_lines = sum(
        int(n)
        for line in git("diff", "--numstat", base).splitlines()
        for n in line.split()[:2]
        if n.isdigit()
    ) + sum(len(Path(p).read_text().splitlines()) for p in untracked if Path(p).is_file())
    print(f"{total:5d}  code lines changed (limit ~{LIMIT}); {all_lines} lines in the whole diff")


if __name__ == "__main__":
    main()
