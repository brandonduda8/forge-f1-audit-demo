"""46 situations about forms, booking tools and chat windows (embed_sites.py), judged the same way as the outside review's."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from small_internet import World, needs_certificates

needs_certificates()

from embed_sites import EMBEDS  # noqa: E402
from test_review_sites import judge  # noqa: E402

IDS = [s[0] for s in EMBEDS]


@pytest.fixture(scope="module")
def runs():
    def go(s):
        w = World(**s[1])
        try:
            return w.check("full"), w.check("light")
        finally:
            w.close()
    with ThreadPoolExecutor(6) as pool:
        return dict(zip(IDS, pool.map(go, EMBEDS)))


@pytest.mark.parametrize("name,_w,faults,maybe,says,never", EMBEDS, ids=IDS)
def test_the_report_is_true(runs, name, _w, faults, maybe, says, never):
    judge(runs[name][0], faults, maybe, says, never)


@pytest.mark.parametrize("name", IDS)
def test_the_free_check_never_contradicts_the_report(runs, name):
    full, light = runs[name]
    said = [t["title"] for t in light.raw["top"]] + [s["top"]["title"] for s in light.raw["sections"] if s["top"]]
    assert not [t for t in said if t not in {f["title"] for f in full.flags.values()}]
