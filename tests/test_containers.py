from command_center.containers import parse_docker_ps

SAMPLE = """\
{"ID":"abc123","Names":"plex","Image":"plexinc/pms-docker:latest","State":"running","Status":"Up 2 days","Ports":"0.0.0.0:32400->32400/tcp"}
{"ID":"def456","Names":"sonarr","Image":"lscr.io/linuxserver/sonarr","State":"exited","Status":"Exited (0) 3 hours ago","Ports":""}

not json at all
"""


def test_parse_docker_ps_reads_json_lines():
    rows = parse_docker_ps(SAMPLE)
    assert [r["name"] for r in rows] == ["plex", "sonarr"]
    assert rows[0]["state"] == "running"
    assert rows[1]["ports"] == ""


def test_parse_docker_ps_skips_bad_lines():
    assert parse_docker_ps("garbage\n{}\n") == []
