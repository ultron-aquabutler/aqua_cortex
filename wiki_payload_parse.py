#!/usr/bin/env python3
"""Parse the wiki-edit payload files in this repo.

The payload format is:

    ## Edit N — <label>

    **old_string:**
    ```
    ...content...
    ```

    **new_string:**
    ```
    ...content...
    ```

The `new_string` blocks contain NESTED code fences (a fenced `bash` block
inside a fenced block), so the obvious regex —

    re.search(r"\\*\\*old_string:\\*\\*\\s*\\n```\\n(.*?)\\n```\\n", text, re.S)

— terminates at the FIRST inner fence and silently returns the WRONG
`old_string` / `new_string` pair. A writer who does that will apply the
wrong edit, or conclude that "all the edits are absent" when they are
merely mis-split.

This parser splits on the `**old_string:**` / `**new_string:**` MARKERS
instead, which is unambiguous, and reports each edit's state against a live
page so a re-apply hazard is visible before anything is written.

Usage:
    python3 wiki_payload_parse.py <payload.md> [--page <page.md>]
                                 [--apply <page.md>] [--out <page.md>]

    --page   report whether each old_string / new_string is present in the
             given page (no writes)
    --apply  apply the edits in order to the given page and write the result
             to --out; refuses to proceed if any old_string does not match
             exactly once, or if any new_string is already present (which
             would duplicate content)
"""
import argparse
import re
import sys

SECTION = re.compile(r"(?m)^## Edit \d+ — ")


def _unwrap(raw):
    """Strip the wrapping fence and any trailing '---' section separator.

    The payload files end each section with:

        <content>
        ```
        (blank)
        ---

    so the separator sits AFTER the closing fence and must be stripped
    first, then the fence.
    """
    raw = raw.strip("\n")
    if raw.startswith("```"):
        raw = raw[3:]
        if raw.startswith("\n"):
            raw = raw[1:]
    raw = raw.rstrip()
    if raw.endswith("---"):
        raw = raw[:-3].rstrip()
    if raw.endswith("```"):
        raw = raw[:-3].rstrip()
    if raw.endswith("---"):
        raw = raw[:-3].rstrip()
    return raw


def parse_edits(text):
    """Return [(label, old_string, new_string), ...] from a payload file."""
    edits = []
    for part in SECTION.split(text)[1:]:
        label, _, body = part.partition("\n")
        label = label.strip()

        o_start = body.find("**old_string:**")
        n_start = body.find("**new_string:**")
        if o_start < 0 or n_start < 0:
            continue

        old_raw = body[o_start + len("**old_string:**"):n_start]
        new_raw = body[n_start + len("**new_string:**"):]

        edits.append((label, _unwrap(old_raw), _unwrap(new_raw)))
    return edits


def report(payload_path, page_path):
    edits = parse_edits(open(payload_path, encoding="utf-8").read())
    print(f"payload : {payload_path}")
    print(f"edits   : {len(edits)}")
    if not page_path:
        for i, (label, old, new) in enumerate(edits, 1):
            print(f"\n--- Edit {i} — {label}")
            print(f"old_string ({len(old)} chars):\n{old}")
            print(f"new_string ({len(new)} chars):\n{new}")
        return 0

    page = open(page_path, encoding="utf-8").read()
    print(f"page    : {page_path} ({len(page)} chars)\n")
    hazard = 0
    for i, (label, old, new) in enumerate(edits, 1):
        oc, nc = page.count(old), page.count(new)
        if nc:
            # the new text is already on the page -> this edit is applied.
            # If the old text is still there too (it usually is: these edits
            # append to it), re-applying would DUPLICATE the added text.
            state = "ALREADY_APPLIED" if oc == 0 else "ALREADY_APPLIED+DUP_RISK"
            if oc:
                hazard += 1
        elif oc == 1:
            state = "APPLICABLE"
        elif oc == 0:
            state = "ORPHANED"
        else:
            state = "AMBIGUOUS_OLD"
        print(f"  Edit {i:2d}  {state:26s} old_x{oc} new_x{nc}   {label[:54]}")
    print()
    if hazard:
        print(f"WARNING: {hazard} edit(s) still have their old_string on the page "
              f"while their new_string is already present.")
        print("         Re-applying would DUPLICATE that content — do not re-run "
              "this payload against a live page.")
    return 0


def apply(payload_path, page_path, out_path):
    edits = parse_edits(open(payload_path, encoding="utf-8").read())
    page = open(page_path, encoding="utf-8").read()

    for i, (label, old, new) in enumerate(edits, 1):
        if page.count(new):
            print(f"REFUSING: Edit {i} ({label}) — new_string is already "
                  f"present in {page_path}; applying would duplicate it.")
            return 1
        c = page.count(old)
        if c != 1:
            print(f"REFUSING: Edit {i} ({label}) — old_string matches {c} times "
                  f"(must be exactly 1).")
            return 1

    running = page
    for label, old, new in edits:
        running = running.replace(old, new, 1)
    open(out_path, "w", encoding="utf-8").write(running)
    print(f"applied {len(edits)} edits -> {out_path}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("payload")
    ap.add_argument("--page", help="live page to report against")
    ap.add_argument("--apply", help="apply the edits to this page")
    ap.add_argument("--out", help="write the applied result here")
    args = ap.parse_args()

    if args.apply:
        if not args.out:
            ap.error("--apply requires --out")
        return apply(args.payload, args.apply, args.out)
    return report(args.payload, args.page)


if __name__ == "__main__":
    sys.exit(main())
