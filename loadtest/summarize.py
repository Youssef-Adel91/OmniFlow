"""Print one line per Locust stage: users, requests/s, p50/p95/p99 (ms) and failures, from the --csv output."""
import csv, sys
prefix, users = sys.argv[1], sys.argv[2]
server_errors = sys.argv[3] if len(sys.argv) > 3 else "?"
rows = list(csv.DictReader(open(prefix + "_stats.csv", encoding="utf-8")))
agg = next(r for r in rows if r["Name"] == "Aggregated")
bad = [f"{r['Name']}: {r['Failure Count']}" for r in rows if r["Name"] != "Aggregated" and int(r["Failure Count"] or 0) > 0]
print(f"users={users:>4} rps={float(agg['Requests/s']):7.1f} p50={agg['50%']:>6} p95={agg['95%']:>6} p99={agg['99%']:>6} req={agg['Request Count']:>6} fail={agg['Failure Count']:>5} server_errors={server_errors:>4}" + (f"  [{'; '.join(bad)}]" if bad else ""))
