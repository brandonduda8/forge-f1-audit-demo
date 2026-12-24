"""The checkup's own limits: a slow, hanging or enormous site must never break a run, outlast the server's
patience or its memory, or be blamed for what we didn't get to."""
from concurrent.futures import ThreadPoolExecutor

from true_site import Site, check, hang, page, run_timeouts
from true_sites_good import DESC, MB, NO_SIZE, base


def test_hanging_links_and_pictures_never_outlast_the_server(tmp_path):
    slow = [Site({"*": hang(120)}) for _ in range(30)]
    links = "".join(f'<a href="/slow{i}">page {i}</a>' for i in range(25)) + "".join(f'<a href="{s.base}/x">out</a>' for s in slow[:8])
    imgs = "".join(f'<img src="{s.base}/p{i}.jpg" alt="x">' for s in slow for i in range(2))
    pages = base(("About us</a>", "About us</a>" + links + imgs))
    pages.update({f"/slow{i}": hang(120) for i in range(25)})
    limit = run_timeouts()

    def go(mode):
        site = Site(dict(pages))
        r = check(site, mode)
        site.close()
        return mode, r
    with ThreadPoolExecutor(3) as pool:
        got = dict(pool.map(go, ("light", "full", "pro")))
    for s in slow:
        s.close()
    for mode, r in got.items():
        assert r.raw["ok"] and r.secs < limit[mode] - 10, (mode, r.secs)
        assert r.raw["grade"]
    r = got["full"]
    assert r.state("6.6") == "unknown" and r.state("1.5") == "unknown" and r.state("1.6") == "unknown"
    assert r.state("4.2") == "pass" and r.state("4.4") == "pass" and r.raw["requests_made"] <= 90
    assert all(p["issues"] == [] or "status" not in {i["id"] for i in p["issues"]} for p in got["pro"].report["pages"])


def test_out_of_time_half_way_keeps_what_was_read():
    pages = base()
    pages["/robots.txt"] = hang(60)
    site = Site(pages)
    r = check(site, "full", env={"RUNNER_TEST_DEADLINE": "4"})
    site.close()
    assert r.raw["ok"] and r.secs < 30
    assert r.state("4.1") == r.state("3.1") == r.state("4.2") == "pass"
    assert r.state("6.6") == r.state("1.5") == "unknown" and set(r.flags) <= {"3.7", "8.2"}


def test_memory_stays_small_with_heavy_pages_and_files():
    blob = "<p>" + "lorem ipsum dolor " * 40 + "</p>"
    heavy = page("Heavy page of words here", DESC, "<h1>x</h1>" + blob * 2000)      # about 1.5 MB of HTML each
    pages = base(("About us</a>", "About us</a>" + "".join(f'<a href="/h{i}">h</a>' for i in range(20)) + "".join(f'<img src="/i{i}.jpg" alt="x">' for i in range(30))))
    pages.update({f"/h{i}": heavy for i in range(20)})
    pages.update({f"/i{i}.jpg": (200, NO_SIZE, b"x" * 4 * MB) for i in range(30)})
    site = Site(pages)
    r = check(site, "pro")
    site.close()
    assert r.raw["ok"] and r.raw["grade"] and r.rss_mb < 300, r.rss_mb
    assert r.state("1.5") == "flag" and "at least" in r.words("1.5")
