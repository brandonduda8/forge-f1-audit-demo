"""The owner's guides, render.yaml, the workflows and the server say the same thing: someone who follows the words ends
up with a working shop. No network."""
import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))


def text(*path):
    with open(os.path.join(REPO, *path), encoding="utf-8") as f:
        return f.read()


LAUNCH, RUNBOOK, RENDER = text("selfserve", "LAUNCH.md"), text("selfserve", "RUNBOOK.md"), text("render.yaml")


def settings(part):
    """(filled in by the blueprint, asked for by Render) of one service."""
    got = re.findall(r"- key: (\w+)[^\n]*\n\s+(value: [^\n]*|sync: false)", part)
    return {n: v[7:].strip().strip('"') for n, v in got if v.startswith("value")}, [n for n, v in got if v == "sync: false"]


API, SITE = (settings(x) for x in RENDER.split("name: apex-checkup\n"))


def step(n):
    return re.search(rf"^## {n}\. .*?(?=^## )", LAUNCH, re.M | re.S).group(0)


def listed(t):
    return re.findall(r"^\| `(\w+)` \|", t, re.M)


def test_the_one_list_names_every_setting_that_render_asks_for():
    api, site = step(2).split("**On `apex-checkup` (the website):**")
    assert sorted(listed(api)) == sorted(API[1]) and sorted(listed(site)) == sorted(SITE[1])
    later = re.search(r"once the services exist: (.*?)\. Leave these", api, re.S).group(1)
    assert set(re.findall(r"`(\w+)`", later)) == {"SITE_ORIGIN", "SQUARE_WEBHOOK_URL", "APEX_API_BASE", "APEX_SITE_ORIGIN"}


def test_nothing_the_blueprint_fills_in_by_itself_keeps_the_shop_closed():
    """A new blueprint once started in practice mode with emails off, and no guide said so."""
    assert API[0]["MAIL_BACKEND"] == "smtp" and API[0]["REPORT_STORE"] == "s3" and API[0]["TRUST_PROXY"] == "1"
    assert API[0]["CHECKUP_PRICE_CENTS"] == "2900" and {"SQUARE_ENV", "SELLING"} <= set(API[1])
    rebuild = RUNBOOK.split("## Build it again from nothing")[1].split("\n## ")[0]
    assert "step 2" in rebuild and "TRUSTED_PROXY_HOPS" in rebuild and "`SQUARE_ENV` is `production`" in rebuild


def test_every_setting_the_server_reads_for_real_sales_is_in_the_list(monkeypatch):
    """Followed to the letter with production values, nothing is missing any more."""
    import mailer
    import server
    for k in list(API[0]) + API[1]:
        monkeypatch.delenv(k, raising=False)
    values = {"SQUARE_ENV": "production", "SELLING": "on", "TRUSTED_PROXY_HOPS": "2", "ADMIN_TOKEN": "x" * 24}
    for name, what in re.findall(r"^\| `(\w+)` \| (.*?) \|", step(2), re.M):
        if name in API[1] and name not in values:
            example = re.search(r"e\.g\. `([^`]+)`", what) or re.search(r"`(you@[^`]+)`", what)
            values[name] = example.group(1) if example else "you@example.com" if "inbox" in what else "some-value-1"
    for k, v in {**API[0], **values}.items():
        monkeypatch.setenv(k, v)
    assert server.missing_settings() == [] and server.admin_token() and server.selling() and mailer.bad_setting() == ""
    assert server.pay.env_name() == "production" and mailer.enabled()


def test_the_guides_point_to_steps_that_exist_and_say_it():
    where = {"TRUSTED_PROXY_HOPS": 3, "apex-watch": 6}
    for word, n in where.items():
        assert word in step(n)
    code = "\n".join(text("selfserve", "api", f) for f in ("server.py", "mailer.py", "vault.py", "square_api.py"))
    code += RENDER + "".join(text(".github", "workflows", f) for f in os.listdir(os.path.join(REPO, ".github", "workflows")))
    for line in (code + RUNBOOK + text("selfserve", "README.md") + text("selfserve", "SQUARE-KIT.md")).splitlines():
        for n in re.findall(r"LAUNCH\.md`?,? \**steps? (\d)", line):
            step(int(n))
            if "TRUSTED_PROXY_HOPS" in line and "steps" not in line:
                assert "step 3" in line, line


def test_the_refund_promise_is_the_same_everywhere():
    terms = text("selfserve", "site", "terms.html")
    assert "within 7 days of a payment" in terms and "in full, no questions asked" in re.sub(r"<[^>]+>", "", terms)
    said = RUNBOOK.split('"I want my money back"')[1][:400]
    assert "7 days" in said and "in full" in said and "no\n  questions asked" in said and "your decision" not in said


# ---------------------------------------------------------------- the checks that guard main

def workflows():
    yaml = pytest.importorskip("yaml")
    d = os.path.join(REPO, ".github", "workflows")
    return {f: yaml.safe_load(text(".github", "workflows", f)) for f in os.listdir(d)}


def test_the_required_checks_are_the_ones_every_pull_request_gets():
    names = set()
    for f, w in workflows().items():
        on = w.get("on") or w.get(True)                           # YAML reads a bare "on" as true
        if not isinstance(on, dict) or "pull_request" not in on or on["pull_request"]:
            continue                                              # one that is limited to some paths may never start
        for key, job in w["jobs"].items():
            each = (job.get("strategy") or {}).get("matrix", {}).get("python-version")
            names |= {f"{job.get('name') or key} ({v})" for v in each} if each else {job.get("name") or key}
    rule = json.loads(text("selfserve", "branch-protection.json"))
    want = rule["required_status_checks"]["contexts"]
    assert set(want) <= names and "public smoke (not required)" in names - set(want)
    assert all(f"`{x}`" in step(1) for x in want)
    assert rule["enforce_admins"] is True and rule["required_pull_request_reviews"]["required_approving_review_count"] == 0
    assert rule["allow_force_pushes"] is rule["allow_deletions"] is False and rule["restrictions"] is None


def test_render_deploys_only_what_passed():
    assert RENDER.count("    autoDeployTrigger: checksPass\n") == RENDER.count("  - type: web\n") == 2


# ---------------------------------------------------------------- the watching workflow

def run_watch(tmp_path, **env):
    import subprocess
    script = "\n".join(x[10:] for x in text(".github", "workflows", "apex-watch.yml").split("        run: |\n")[1].splitlines())
    (tmp_path / "bin").mkdir(exist_ok=True)
    for name, body in (("sleep", "exit 0"), ("curl", 'echo "$@" >> "$T/asked"\nwhile [ "$1" != -o ]; do shift; done; echo "{}" > "$2"; printf 200')):
        (tmp_path / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
        (tmp_path / "bin" / name).chmod(0o755)
    return subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, env={
        "PATH": f"{tmp_path}/bin:" + os.environ["PATH"], "T": str(tmp_path), "RUNNER_TEMP": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"), **env})


def test_a_watcher_that_is_switched_off_says_so_loudly(tmp_path):
    p = run_watch(tmp_path)
    assert p.returncode == 0 and p.stdout.startswith("::warning ") and "APEX_API_BASE" in p.stdout
    assert "switched off" in (tmp_path / "summary").read_text() and not (tmp_path / "asked").exists()


def test_the_watcher_tells_the_server_who_it_is(tmp_path):
    p = run_watch(tmp_path, APEX_API_BASE="https://api.example/")
    assert p.returncode == 0 and "::warning" not in p.stdout and "Everything works." in p.stdout
    assert "https://api.example/health?deep=1&by=watch" in (tmp_path / "asked").read_text()
