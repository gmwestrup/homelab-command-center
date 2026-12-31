---
name: Scan or device problem
about: A device was missed, misread, or a CSV row was wrongly rejected
labels: discovery
---

**What it did** (device missing / wrong address / row rejected / same device listed twice)

**What it should have done**

**Where the data came from** (Windows `arp -a` / Linux `ip neigh` / router CSV / DHCP CSV)

**A few example lines** (keep the exact layout, but use made-up values such as `192.0.2.10` and `02:00:00:00:00:10`)
```
192.0.2.10    02-00-00-00-00-10    dynamic
```

**Settings used** (scan range written as `192.168.x.0/24`, network label)

**Version and platform** (version shown in the sidebar, and Windows / Docker)
