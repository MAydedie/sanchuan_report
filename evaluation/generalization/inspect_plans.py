"""Read a compact, business-relevant view of collected plans for item-level review."""
import json, sys
from pathlib import Path
from collect import read
def show(p):
    if not p: return "未交付"
    gh=p["graph_hints"]
    ids={t["ref"]:t["selector"]["properties"]["table"] for t in gh["tables"]}
    lines=[str(p["status"])+" "+str(p["semantics"].get("grain",""))+" "+str(p["open_items"]), "TABLES "+str(list(ids.values()))]
    fields=[t["selector"]["properties"]["table"]+":"+str(t["column_names"]) for t in gh["tables"] if t["column_names"]]
    lines.append("FIELDS "+" ".join(fields))
    for j in gh["joins"]:
        lines.append("J "+str((ids.get(j["left_table_ref"]),ids.get(j["right_table_ref"]),j.get("selector",{}).get("properties",{}).get("keys"),j.get("join_kind"),j["purpose"],j.get("expression_hint",{}))))
    for step in p["semantics"]["steps"]:
        lines.append("S "+str((step["op"],step["args"],step["inputs"])))
    if p["semantics"].get("calculation_preview"):
        lines.append("PREVIEW "+str(p["semantics"]["calculation_preview"]))
    return "\n".join(lines)
if __name__=="__main__":
    rows=read(Path(sys.argv[1]))["rows"]
    for cid in sys.argv[2:] or rows:
        if cid in rows: print("\n",cid,show(rows[cid]["packet"]))
