"""Project timeline shared by every scene.

A task is a 6-round project; round r happens on ``ROUND_NOW[r - 1]``. Exactly one
environmental change happens right before ``CHANGE_ROUND``; records created after
``FREEZE_AT`` are the "new" ones a version freeze or a new flow can hide.
"""
ROUND_NOW = [f"2026-{m:02d}-02T09:00:00" for m in range(4, 10)]
N_ROUNDS = len(ROUND_NOW)
CHANGE_ROUND = 4
FREEZE_AT = ROUND_NOW[CHANGE_ROUND - 2]
CHANGE_DATE = "2026-06-20"
