"""Build site/data from synthetic posts, to look at the site without any network or API key.

    python -m tests.demo            writes site/data (gitignored) from 400 invented posts

The posts are invented (names end in .example). Never publish this output as if it were real.
"""
from __future__ import annotations

import os
import tempfile

from pipeline import common, run
from tests.fakes import NOW, FakeClient, FakeSession, make_projects


def main(n: int = 400) -> None:
    work = tempfile.mkdtemp(prefix="sl-demo-")
    os.environ.setdefault("SL_DATA", f"{work}/data")
    os.environ.setdefault("SL_CACHE", f"{work}/cache")
    projects = make_projects(n=n, days=28)
    log = run.run(FakeSession(projects), FakeClient(projects), NOW)
    print(log)
    print("site data written to", common.site_dir() / "data")


if __name__ == "__main__":
    main()
