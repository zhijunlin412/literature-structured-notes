# -*- coding: utf-8 -*-
"""生成最小示例输入并真实运行流水线（示意示例，非正式案例答案）。"""
import csv, subprocess, sys, os
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))

def mojibake(s):
    return s.encode("utf-8").decode("latin-1")

with open(os.path.join(HERE, "raw.csv"), "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Sample ID", "Date", "pH", mojibake("Cd (μg/mL)")])
    w.writerow(["A-01", "2026/01/05", "7.2", "3.4"])
    w.writerow(["a01", "2026/01/05", "", "3.4"])          # 近似重复（字段更少，被删）
    w.writerow(["A-02", "2026-01-06", "15.1", "n.d."])    # 超范围 + 未检出
    w.writerow(["A-03", "2026/01/07", "-999", "2.0"])     # 录入缺失

rules = {
    "column_map": {"Sample ID": "sample_id", "Date": "date", "pH": "ph",
                   "Cd (Î¼g/mL)": "cd", "Cd (μg/mL)": "cd"},
    "key": ["sample_id"],
    "fields": {
        "date": {"type": "date"},
        "ph": {"type": "float", "range": [0, 14]},
        "cd": {"type": "float", "unit_out": "mg/L",
               "unit_in": {"μg/mL": 0.001, "µg/mL": 0.001, "ug/mL": 0.001},
               "unit_assumed": "μg/mL"}
    },
    "duplicates": {"enabled": True, "fuzzy": True, "keep": "most_complete"}
}
import json
with open(os.path.join(HERE, "rules.json"), "w", encoding="utf-8") as f:
    json.dump(rules, f, ensure_ascii=False, indent=2)

script = os.path.join(HERE, "..", "..", "scripts", "clean_table.py")
r = subprocess.run([sys.executable, script,
                    "--table", os.path.join(HERE, "raw.csv"),
                    "--rules", os.path.join(HERE, "rules.json"),
                    "--out", os.path.join(HERE, "out")],
                   capture_output=True, text=True, encoding="utf-8")
print(r.stdout, r.stderr)
sys.exit(r.returncode)
