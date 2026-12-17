"""Audit the published Snapshot CSVs offline. No server or model is invoked."""
import csv
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean, median

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"
KEYS = "phase sequence pair concurrency "
BATCH = KEYS + "first_s a_s b_s c_s total_s settled_s peak successes failures api_calls ids_ok png_ok batch_ok errors"
REQUEST = KEYS + "direction request_id returned_id ids_ok png_ok sent_s api_start_s api_end_s api_calls api_status completed_s error"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(folder, name, columns):
    path = folder / name
    if not path.is_file():
        raise ValueError(f"Missing evidence file: {name}")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        require(reader.fieldnames == columns.split(), f"{name}: unexpected header")
        for row in reader:
            where = f"{name}:{reader.line_num}"
            require(None not in row and None not in row.values(), f"{where}: wrong column count")
            for key, value in row.items():
                if key.endswith("_s") and (value or key not in ("total_s", "first_s")):
                    try:
                        number = Decimal(value)
                    except InvalidOperation as exc:
                        raise ValueError(f"{where}: invalid {key}") from exc
                    require(number.is_finite() and number >= 0, f"{where}: invalid {key}")
                    row[key] = number
            yield row


def check(row, **expected):
    for key, value in expected.items():
        want = value if isinstance(value, Decimal) else str(value)
        require(row[key] == want, f"sequence {row['sequence']}: inconsistent {key}")


def audit_batch(batch, rows):
    seq = batch["sequence"]
    require(sorted(r["direction"] for r in rows) == ["1", "2", "3"],
            f"sequence {seq}: need one request per direction")
    good, times, events = [], {}, []
    for row in rows:
        direction = row["direction"]
        check(row, phase=batch["phase"], pair=batch["pair"], concurrency=batch["concurrency"],
              request_id=f"request-{direction}", api_calls=1)
        sent, start, end, done = (row[k] for k in ("sent_s", "api_start_s", "api_end_s", "completed_s"))
        require(sent <= start < end <= done, f"sequence {seq}: invalid HTTP interval")
        events.extend([(start, 1), (end, -1)])
        times[direction] = done
        check(row, ids_ok=row["request_id"] == row["returned_id"])
        require(row["png_ok"] in ("True", "False"), f"sequence {seq}: invalid png_ok")
        success = row["ids_ok"] == row["png_ok"] == "True" and row["api_status"] == "200"
        require(success == (not row["error"]), f"sequence {seq}: conflicting request status")
        if success:
            good.append(done)

    # Intervals are half-open. When timestamps tie, process the end first.
    active = peak = 0
    for _, change in sorted(events):
        active += change
        peak = max(peak, active)
    ok = len(good) == 3
    last = max(times.values())
    check(batch, successes=len(good), failures=3-len(good), api_calls=len(rows),
          first_s=min(good, default=""), a_s=times["1"], b_s=times["2"], c_s=times["3"],
          total_s=last if ok else "", settled_s=last, batch_ok=ok, peak=peak,
          ids_ok=all(r["ids_ok"] == "True" for r in rows),
          png_ok=all(r["png_ok"] == "True" for r in rows),
          errors="|".join(r["error"] for r in sorted(rows, key=lambda r: r["direction"]) if r["error"]))
    require(peak == int(batch["concurrency"]), f"sequence {seq}: unexpected peak")
    return len(good), peak


def verify(folder):
    batches = list(read(folder, "concurrency_benchmark.csv", BATCH))
    groups = defaultdict(list)
    for row in read(folder, "concurrency_timeline.csv", REQUEST):
        groups[row["sequence"]].append(row)
    ids = {str(i) for i in range(1, 23)}
    require(len(batches) == 22 and {b["sequence"] for b in batches} == ids,
            "Expected 22 unique batches (2 warmups + 20 measurements)")
    require(set(groups) == ids, "Timeline and batch sequences differ")
    samples = {1: [], 3: []}
    for batch in batches:
        index = int(batch["sequence"]) - 1
        pair, position = divmod(index, 2)
        limit = ((1, 3) if pair % 2 else (3, 1))[position]
        check(batch, phase="measure" if pair else "warmup", pair=pair, concurrency=limit)
        count, peak = audit_batch(batch, groups[batch["sequence"]])
        if pair:
            samples[limit].append((batch, count, peak))
        else:
            print(f"warmup limit={limit}: {count}/3 successful (excluded)")
            require(count == 3, "Unexpected warmup failure in published data")

    averages = {}
    for limit, data in samples.items():
        require(len(data) == 10, f"limit={limit}: expected 10 measurements")
        passed = sum(n for _, n, _ in data)
        total = len(data) * 3
        complete = [b for b, n, _ in data if n == 3]
        print(f"limit={limit} batches={len(data)} success={passed} failure={total-passed} "
              f"rate={passed/total:.2%} calls={total} peak={max(p for _, _, p in data)}")
        require(complete, f"limit={limit}: no successful batches")
        print("seconds      mean     median        min        max")
        for field in ("first_s", "a_s", "b_s", "c_s", "total_s"):
            values = [b[field] for b in complete]
            print(f"{field:8} {mean(values):10.7f} {median(values):10.7f} "
                  f"{min(values):10.7f} {max(values):10.7f}")
        averages[limit] = mean(b["total_s"] for b in complete)
        require(passed == total, f"limit={limit}: failures contradict the published result")
    serial, parallel = averages[1], averages[3]
    print(f"reduction={(serial-parallel)/serial:.2%} speedup={serial/parallel:.2f}x")
    require((serial, parallel) == (Decimal("3.179940"), Decimal("1.0790775")),
            "Computed means differ from the published baseline")


def verify_planning(folder):
    columns = "case input_type mock_suggestion applied blocked tokenize_calls chat_calls from_step to_step result"
    rows = list(read(folder, "planning_summary.csv", columns))
    require(sorted(r["case"] for r in rows) == ["1", "2", "2b", "3", "4", "5"],
            "Expected six distinct planning cases")
    for r in rows:
        calls = "0" if r["case"] == "2" else "1"
        require(r["result"] == "PASS" and r["chat_calls"] == r["tokenize_calls"] == calls,
                f"Planning case {r['case']}: unexpected verdict or call count")
    print("Planning summary: 6 recorded passes; call counts checked (no replay)")


if __name__ == "__main__":
    try:
        verify(EVIDENCE)
        verify_planning(EVIDENCE)
    except (OSError, ValueError, ArithmeticError, csv.Error) as exc:
        sys.exit(f"Evidence error: {exc}")
    print("OK: archived CSV checks passed")
