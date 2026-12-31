import pytest

from command_center.discovery import (
    filter_scope,
    in_scope,
    parse_ip_neigh,
    parse_networks,
    parse_proc_arp,
    parse_windows_arp,
)

NEIGH = """\
192.0.2.10 dev eth0 lladdr 02:00:00:00:00:10 REACHABLE
192.0.2.11 dev eth0 lladdr 02:00:00:00:00:11 FAILED
198.51.100.5 dev eth0 lladdr 02:00:00:00:00:12 STALE
fe80::1 dev eth0 lladdr 02:00:00:00:00:13 REACHABLE
"""

WINDOWS_ARP = """\

Interface: 192.0.2.5 --- 0x8
  Internet Address      Physical Address      Type
  192.0.2.1             00-11-22-33-44-55     dynamic
  192.0.2.10            02-00-00-00-00-10     dynamic
  192.0.2.255           ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
"""


def test_parse_ip_neigh_skips_failed_and_ipv6():
    obs = parse_ip_neigh(NEIGH)
    assert [(o.ip, o.mac) for o in obs] == [
        ("192.0.2.10", "02:00:00:00:00:10"),
        ("198.51.100.5", "02:00:00:00:00:12"),
    ]


def test_parse_windows_arp_keeps_dynamic_and_static_entries():
    obs = parse_windows_arp(WINDOWS_ARP)
    assert [(o.ip, o.mac) for o in obs] == [
        ("192.0.2.1", "00:11:22:33:44:55"),
        ("192.0.2.10", "02:00:00:00:00:10"),
        ("192.0.2.255", "ff:ff:ff:ff:ff:ff"),
        ("224.0.0.22", "01:00:5e:00:00:16"),
    ]


def test_parse_proc_arp_keeps_only_complete_entries():
    text = (
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.0.2.10      0x1         0x2         02:00:00:00:00:10     *        eth0\n"
        "192.0.2.12      0x1         0x0         00:00:00:00:00:00     *        eth0\n"
    )
    obs = parse_proc_arp(text)
    assert [o.ip for o in obs] == ["192.0.2.10"]


def test_scope_filters_out_of_range_addresses():
    networks = parse_networks("192.0.2.0/24")
    kept = filter_scope(parse_ip_neigh(NEIGH), networks)
    assert [o.ip for o in kept] == ["192.0.2.10"]
    assert in_scope("192.0.2.200", networks)
    assert not in_scope("198.51.100.5", networks)


def test_empty_scope_means_nothing_to_scan():
    assert parse_networks("") == []


def test_overly_broad_scope_is_refused():
    with pytest.raises(ValueError, match="too broad"):
        parse_networks("10.0.0.0/8")


def test_ipv6_scope_is_refused():
    with pytest.raises(ValueError, match="IPv4"):
        parse_networks("2001:db8::/64")
