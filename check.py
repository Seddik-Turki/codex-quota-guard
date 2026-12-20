from guard import decision, popup, update


def read(a, b, reset=1000, allow=True):
    return dict(
        allowed=allow,
        blocked=False,
        primary=dict(windowDurationMins=300, usedPercent=a, resetsAt=reset),
        secondary=dict(windowDurationMins=10080, usedPercent=b, resetsAt=5000),
    )


s, e = update({}, read(0, 0), 1)
assert decision(s, 1) and not decision(s, 82)
s, e = update(s, read(94, 40), 2)
assert len(e) == 13 and decision(s, 2)
s, e = update(s, read(94, 40), 3)
assert not e
s, e = update(s, read(95, 40), 4)
assert not decision(s, 4) and s["mode"] == "reserve"
s, e = update(s, read(100, 40), 5)
assert s["mode"] == "limit" and not decision(s, 5)
s, e = update(s, read(0, 40, 2000, False), 1001)
assert not decision(s, 1001) and "reset" in e[0]
s, e = update(s, read(0, 40, 2000), 1002)
assert decision(s, 1002) and e
s, e = update(s, read(0, 100, 2000), 1003)
assert not decision(s, 1003)
s, e = update(s, {}, 1004)
assert not decision(s, 1004)
popup("render test", True)
print(
    "PASS thresholds, deduplication, both windows, stop, reset, stale/unknown, rendering"
)
