from controller_v1 import choose_policy

CONFIRM_SAMPLES = 3

tests = [
    ("LOW", 10.0, 20.0),
    ("LOW", 10.0, 20.0),
    ("MEDIUM", 20.0, 45.0),
    ("MEDIUM", 20.0, 45.0),
    ("MEDIUM", 20.0, 45.0),
    ("HIGH", 35.0, 70.0),
    ("HIGH", 35.0, 70.0),
    ("HIGH", 35.0, 70.0),
]

candidate = None
consecutive = 0
failures = 0

print("========== FragTune Controller Test V1 ==========")

for sample, (expected, pressure, indicator) in enumerate(tests, 1):
    policy, reason = choose_policy(pressure, indicator)

    if policy != expected:
        failures += 1

    if policy == candidate:
        consecutive += 1
    else:
        candidate = policy
        consecutive = 1

    confirmed = consecutive >= CONFIRM_SAMPLES

    print(
        f"Sample {sample}: expected={expected}, actual={policy}, "
        f"count={consecutive}, confirmed={confirmed}"
    )

print("-" * 52)

if failures == 0:
    print("PASS: All policy-selection tests passed.")
else:
    print(f"FAIL: {failures} policy-selection test(s) failed.")

print("Safety: Synthetic inputs only; no kernel settings changed.")
