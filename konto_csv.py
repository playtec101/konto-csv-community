#!/usr/bin/env python3
"""Local-only conservative CSV classification. Python standard library, no API."""
import argparse, csv, datetime as dt, hashlib, json, os, re, sys, unicodedata
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

class Invalid(ValueError): pass
TYPES = {"group","expense","income","refund","savings","investment","principal","transfer","card_settlement","unassigned"}
ROLES = {"giro","credit_card","savings","investment","loan","other"}
DIRECTIONS = {"in","out"}
REQ_COLUMNS = {"booking_date","amount","currency","text","original_category","status"}
OPT_COLUMNS = {"value_date","bank_id","reconcile_group","statement_group","document_ref"}
COMPLETE = {"categorized","reconciled_transfer"}

def fail(msg): raise Invalid(msg)
def canonical(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def digest(x): return hashlib.sha256(canonical(x).encode("utf-8")).hexdigest()
def norm(s): return " ".join(unicodedata.normalize("NFKC",s).casefold().split())
def unique_object(pairs):
    out={}
    for k,v in pairs:
        if k in out: fail("Duplicate JSON key")
        out[k]=v
    return out
def load_json(p):
    def bad_constant(_): fail("Non-finite JSON number")
    return json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=unique_object,parse_constant=bad_constant)
def date_value(s,fmt):
    try:
        # strptime accepts zero-less forms; reformat ensures mapping is strict and unambiguous.
        d=dt.datetime.strptime(s,fmt).date()
        if d.strftime(fmt)!=s: fail("Date does not match configured format")
        return d.isoformat()
    except (ValueError,TypeError): fail("Invalid or ambiguous date")
def minor_amount(s,dec,group,places,sign):
    if not isinstance(s,str): fail("Missing amount")
    s=s.strip()
    if not s or len(s)>40: fail("Invalid amount")
    digits=r"[0-9]+"
    if group:
        digits=r"(?:[0-9]+|[0-9]{1,3}(?:"+re.escape(group)+r"[0-9]{3})+)"
    fraction="" if places==0 else r"(?:"+re.escape(dec)+r"[0-9]{1,"+str(places)+r"})?"
    if not re.fullmatch(r"[+-]?"+digits+fraction,s): fail("Invalid amount format or excessive precision")
    if group: s=s.replace(group,"")
    if dec!=".": s=s.replace(dec,".")
    # Decimal is exact; cap input size within default Decimal precision.
    d=Decimal(s)
    if len(d.as_tuple().digits)>18: fail("Amount too large")
    v=d*(Decimal(10)**places)
    if v!=v.to_integral_value(): fail("Amount is not exactly representable")
    a=int(v)
    return a if sign=="inflow_positive" else -a
def display(a,places):
    sig="-" if a<0 else ""
    s=str(abs(a))
    if places==0:return sig+s
    s=s.zfill(places+1)
    return sig+s[:-places]+"."+s[-places:]
def expect_dict(v,label):
    if not isinstance(v,dict):fail(label+" must be an object")
    return v
def str_list(v,label):
    if not isinstance(v,list) or any(not isinstance(x,str) or not norm(x) for x in v):fail(label+" must be a list of non-empty strings")
    return v
def required_str(v,label):
    if not isinstance(v,str) or not v.strip():fail(label+" missing or empty")
    return v
def validate_catalog(doc):
    doc=expect_dict(doc,"catalog")
    if doc.get("schema")!=1 or type(doc.get("schema")) is not int:fail("Catalog schema")
    cats=doc.get("categories")
    if not isinstance(cats,list) or not cats:fail("Categories missing")
    m={}
    for c in cats:
        c=expect_dict(c,"category")
        k=required_str(c.get("id"),"category id")
        if not re.fullmatch(r"[a-z][a-z0-9_.-]*",k) or k in m:fail("Duplicate/invalid category id")
        required_str(c.get("label"),"category label")
        if c.get("type") not in TYPES:fail("Invalid category type")
        if c.get("parent") is not None and not isinstance(c["parent"],str):fail("Invalid parent")
        m[k]=c
    if "unassigned" not in m or m["unassigned"]["type"]!="unassigned":fail("unassigned category required")
    for k,c in m.items():
        seen={k};parent=c.get("parent")
        while parent:
            if parent not in m or parent in seen or m[parent]["type"]!="group":fail("Invalid category parent/cycle")
            seen.add(parent);parent=m[parent].get("parent")
    return m
def validate_rules(doc,cats,scope):
    doc=expect_dict(doc,"rules")
    if type(doc.get("schema")) is not int or doc["schema"]!=1 or not isinstance(doc.get("rules"),list):fail("Rules schema")
    out=[];ids=set()
    for r in doc["rules"]:
        r=dict(expect_dict(r,"rule"));rid=required_str(r.get("rule_id"),"rule id")
        if rid in ids or not re.fullmatch(r"[a-z][a-z0-9_.-]*",rid):fail("Duplicate/invalid rule id")
        ids.add(rid)
        if type(r.get("enabled")) is not bool or type(r.get("priority")) is not int:fail("Rule enabled/priority invalid")
        if r.get("account") is None and r.get("role") is None:fail("Rule needs account or role")
        if r.get("account") is not None:required_str(r["account"],"rule account")
        if scope=="community" and r.get("account") is not None:fail("Community rules must use generic role, not local account")
        if r.get("role") is not None and r["role"] not in ROLES:fail("Rule invalid role")
        if r.get("direction") not in DIRECTIONS:fail("Rule direction required")
        all_=str_list(r.get("text_all",[]),"text_all");any_=str_list(r.get("text_any",[]),"text_any")
        if not all_ and not any_:fail("Rule needs transaction-text markers")
        if r.get("category") not in cats or cats[r["category"]]["type"] in {"group","unassigned"}:fail("Rule invalid category")
        if not isinstance(r.get("comment"),str) or not isinstance(r.get("tests"),list) or not r["tests"]:fail("Rule comment and test cases required")
        if not compatible(cats[r["category"]]["type"],r["direction"]):fail("Rule category/direction incompatible")
        r["text_all"]=[norm(x) for x in all_];r["text_any"]=[norm(x) for x in any_];r["scope"]=scope
        for t in r["tests"]:
            t=expect_dict(t,"rule test"); expected=t.get("match")
            if type(expected) is not bool or t.get("role") not in ROLES or t.get("direction") not in DIRECTIONS or not isinstance(t.get("text"),str) or not isinstance(t.get("account",""),str):fail("Invalid rule test")
            actual=match(r,{"account":t.get("account",""),"role":t["role"],"direction":t["direction"],"text":t["text"]},check_enabled=False)
            if actual!=expected:fail("Rule self-test failed: "+rid)
        out.append(r)
    return out
def compatible(kind,direction):
    return not ((kind=="expense" and direction!="out") or (kind in {"income","refund"} and direction!="in"))
def match(r,row,check_enabled=True):
    t=norm(row["text"])
    return ((r["enabled"] or not check_enabled) and (r.get("account") is None or r["account"]==row["account"]) and (r.get("role") is None or r["role"]==row["role"]) and r["direction"]==row["direction"] and all(w in t for w in r["text_all"]) and (not r["text_any"] or any(w in t for w in r["text_any"])))
def validate_manifest(cfg):
    cfg=expect_dict(cfg,"manifest")
    if type(cfg.get("schema")) is not int or cfg["schema"]!=1:fail("Manifest schema")
    curr=expect_dict(cfg.get("currency_minor_units"),"currency_minor_units")
    if not curr or any(not re.fullmatch(r"[A-Z]{3}",k) or type(v) is not int or not 0<=v<=3 for k,v in curr.items()):fail("Invalid currency minor units")
    sources=cfg.get("sources")
    if not isinstance(sources,list) or not sources:fail("No CSV sources")
    ids=set();accounts={}
    for src in sources:
        src=expect_dict(src,"source")
        sid=required_str(src.get("source_id"),"source id")
        if sid in ids:fail("Duplicate source id")
        ids.add(sid)
        required_str(src.get("path"),"CSV path")
        acct=required_str(src.get("account"),"account alias")
        role=src.get("role")
        if role not in ROLES:fail("Unknown account role")
        if acct in accounts and accounts[acct]!=role:fail("Conflicting roles for same account")
        accounts[acct]=role
        if src.get("sign") not in {"inflow_positive","outflow_positive"}:fail("Explicit sign convention required")
        if src.get("encoding") not in {"utf-8","utf-8-sig","cp1252"}:fail("Encoding must be explicit")
        if src.get("delimiter") not in {",",";","\t"}:fail("Delimiter must be explicit")
        if src.get("date_format") not in {"%Y-%m-%d","%d.%m.%Y","%d/%m/%Y","%m/%d/%Y"}:fail("Date format must be explicit")
        if src.get("decimal_separator") not in {".",","}:fail("Decimal separator must be explicit")
        g=src.get("group_separator")
        if g not in {None,".",","," ","\u00a0","'"} or g==src["decimal_separator"]:fail("Invalid group separator")
        c=expect_dict(src.get("columns"),"column map")
        if not REQ_COLUMNS<=set(c) or not set(c)<=REQ_COLUMNS|OPT_COLUMNS or len(c.values())!=len(set(c.values())):fail("Column mapping missing, duplicate or unknown")
        for value in c.values():required_str(value,"column name")
        if "bank_id" in c and src.get("bank_id_is_genuine") is not True:fail("Bank ID use requires explicit genuine ID confirmation")
        st=expect_dict(src.get("status_values"),"status values")
        if not st or set(st.values())!={"booked","pending"}:fail("Status mapping must identify booked and pending explicitly")
        if len(set(norm(k) for k in st))!=len(st):fail("Duplicate normalized status mapping")
        src["status_values"]={norm(k):v for k,v in st.items()}
    w=cfg.get("transfer_window_days",3)
    if type(w) is not int or not 0<=w<=31:fail("Invalid reconciliation date window")
    return cfg
def source_rows(src,base,curr):
    rows=[];errors=[];sid=src["source_id"]
    rownum=0
    try:
        with (base/src["path"]).open("r",encoding=src["encoding"],newline="") as f:
            reader=csv.reader(f,delimiter=src["delimiter"],strict=True)
            header=next(reader,None)
            if not header or len(header)!=len(set(header)) or not set(src["columns"].values())<=set(header):
                return rows,[{"source_id":sid,"error":"Missing or duplicate CSV header; source not processed"}]
            for fields in reader:
                rownum+=1
                row={"row_id":sid+":"+str(rownum),"source_id":sid,"csv_line_end":reader.line_num,"account":src["account"],"role":src["role"],"raw_fields":fields,"raw_headers":header,"classification_status":"parse_error","review_reasons":[]}
                try:
                    if len(fields)!=len(header):fail("CSV row column count mismatch")
                    d=dict(zip(header,fields));mapped={k:d[v] for k,v in src["columns"].items()}
                    c=mapped["currency"].strip().upper()
                    if c not in curr:fail("Currency missing or not configured")
                    a=minor_amount(mapped["amount"],src["decimal_separator"],src.get("group_separator"),curr[c],src["sign"])
                    booked=date_value(mapped["booking_date"].strip(),src["date_format"])
                    value=mapped.get("value_date","").strip()
                    status=src["status_values"].get(norm(mapped["status"]))
                    if status is None:fail("Unknown booking status")
                    row.update({"booking_date":booked,"value_date":date_value(value,src["date_format"]) if value else None,"currency":c,"minor_units":curr[c],"amount_minor":a,"amount":display(a,curr[c]),"direction":"in" if a>0 else "out" if a<0 else "zero","text":mapped["text"],"original_category":mapped["original_category"],"booking_status":status,"bank_id":mapped.get("bank_id","").strip() or None,"reconcile_group":mapped.get("reconcile_group","").strip() or None,"statement_group":mapped.get("statement_group","").strip() or None,"document_ref":mapped.get("document_ref","").strip() or None,"classification_status":"pending" if status=="pending" else "unclassified"})
                    row["fingerprint"]=digest([row["account"],booked,row["value_date"],c,a,norm(row["text"])])
                except Invalid as exc:row["review_reasons"].append(str(exc))
                rows.append(row)
    except (OSError,UnicodeError,csv.Error) as exc:
        # Never silently ignore unreadable remainder; no private traceback.
        errors.append({"source_id":sid,"rows_parsed":rownum,"error":"CSV source unreadable or incomplete ("+type(exc).__name__+")"})
    return rows,errors
def reason(row,why):
    if why not in row["review_reasons"]:row["review_reasons"].append(why)
    row["classification_status"]="review"
def fallback_key(r):return(r["account"],r["booking_date"],r["currency"],r["amount_minor"])
def classify(rows,cats,rules,mapping,window):
    booked=[r for r in rows if r["classification_status"]=="unclassified"]
    keys=Counter(fallback_key(r) for r in booked)
    bybank=defaultdict(list);byfinger=defaultdict(list)
    for r in booked:
        if r["bank_id"]:bybank[(r["account"],r["bank_id"])].append(r)
        byfinger[r["fingerprint"]].append(r)
    for group in bybank.values():
        if len(group)>1:
            for r in group:reason(r,"Duplicate genuine bank reference; retained for review")
    for group in byfinger.values():
        if len(group)>1 and (any(not r["bank_id"] for r in group) or len({r["bank_id"] for r in group})!=len(group)):
            for r in group:reason(r,"Duplicate fingerprint; retained, not deleted")
    for r in booked:
        r.update({"category":"unassigned","category_source":None,"rule_ids":[],"reconciliation":None})
        if r["classification_status"]=="review":continue
        if r["direction"]=="zero":reason(r,"Zero-amount booking requires review");continue
        hits=[q for q in rules if match(q,r)]
        if hits:
            top=max(q["priority"] for q in hits);winners=[q for q in hits if q["priority"]==top]
            r["rule_ids"]=sorted(q["scope"]+":"+q["rule_id"] for q in winners)
            targets={q["category"] for q in winners}
            if len(targets)!=1:reason(r,"Conflicting equal-priority rules");continue
            category=next(iter(targets));r["category_source"]="explicit_rule"
        else:
            if keys[fallback_key(r)]!=1:reason(r,"Ambiguous account/date/currency/minor-amount key; export category fallback blocked");continue
            if not r["original_category"].strip():reason(r,"export category empty");continue
            category=mapping.get(r["original_category"])
            if not category:reason(r,"export category unmapped");continue
            r["category_source"]="export_unique_key"
        if not compatible(cats[category]["type"],r["direction"]):
            reason(r,"Category incompatible with booking direction");r["category_source"]=None;continue
        r["category"]=category;r["category_type"]=cats[category]["type"];r["classification_status"]="categorized"
        if r["reconcile_group"] and r["category_type"] not in {"transfer","card_settlement"}:
            reason(r,"Reconciliation reference on non-transfer classification; review")
        if r["category_type"] in {"transfer","card_settlement"}:
            r["reconciliation"]="unresolved";reason(r,"Reconciliation evidence missing or ambiguous")
    # Explicit reference group + exact amount/currency/opposite sign + distinct accounts + compatible roles.
    groups=defaultdict(list)
    for r in booked:
        if r["reconcile_group"]:groups[r["reconcile_group"]].append(r)
    for g in groups.values():
        if len(g)!=2:continue
        a,b=g
        if any(x.get("reconciliation")!="unresolved" or x["review_reasons"]!=["Reconciliation evidence missing or ambiguous"] for x in g):continue
        if a["category_type"]!=b["category_type"] or a["account"]==b["account"] or a["currency"]!=b["currency"] or a["amount_minor"]+b["amount_minor"]!=0 or a["amount_minor"]==0:continue
        if abs((dt.date.fromisoformat(a["booking_date"])-dt.date.fromisoformat(b["booking_date"])).days)>window:continue
        if a["category_type"]=="card_settlement":
            if {a["role"],b["role"]}!={"giro","credit_card"}:continue
            giro=a if a["role"]=="giro" else b
            if giro["direction"]!="out":continue
            card=b if giro is a else a
            reference=card.get("statement_group")
            # Verify individual card postings in an explicit local statement group, never infer from dates.
            # A missing statement or opening balance/carry-over keeps settlement provisional.
            if not reference or (giro.get("statement_group") and giro["statement_group"]!=reference):
                for x in g:reason(x,"Counterpart matched but card statement identity missing or inconsistent");x["counterpart_row_id"]=(b if x is a else a)["row_id"]
                continue
            details=[r for r in rows if r.get("statement_group")==reference and r["account"]==card["account"] and r is not card]
            valid=bool(details) and all(r.get("currency")==card["currency"] and r.get("booking_status")=="booked"
                and r["classification_status"]=="categorized" and r.get("category_type") not in {"transfer","card_settlement"}
                and r["direction"]!="zero" for r in details)
            if not valid or sum(r.get("amount_minor",0) for r in details)+card["amount_minor"]!=0:
                for x in g:reason(x,"Counterpart matched but individual card statement postings incomplete or unequal");x["counterpart_row_id"]=(b if x is a else a)["row_id"]
                continue
            for x in g:x["statement_reconciliation"]={"status":"matched_exact_detail_net","statement_group":reference,"detail_row_ids":[r["row_id"] for r in details]}
        for x,y in [(a,b),(b,a)]:
            x["classification_status"]="reconciled_transfer";x["reconciliation"]="matched_explicit_reference";x["counterpart_row_id"]=y["row_id"];x["review_reasons"]=[]
def totals(rows):
    by=defaultdict(lambda:{"raw_booked_signed_minor":0,"raw_booked_in_minor":0,"raw_booked_out_minor":0,"ordinary_income_minor":0,"ordinary_expense_minor":0,"refunds_minor":0,"review_signed_minor":0,"review_in_minor":0,"review_out_minor":0,"review_count":0,"pending_signed_minor":0,"pending_count":0,"categories":defaultdict(lambda:{"signed_minor":0,"in_minor":0,"out_minor":0,"count":0}),"nonordinary":defaultdict(lambda:{"signed_minor":0,"in_minor":0,"out_minor":0,"count":0})})
    def add(bucket,a):
        bucket["signed_minor"]+=a;bucket["in_minor"]+=max(a,0);bucket["out_minor"]+=max(-a,0);bucket["count"]+=1
    for r in rows:
        if "amount_minor" not in r:continue
        month=r["booking_date"][:7];p=by[(month,r["currency"])];a=r["amount_minor"]
        if r["classification_status"]=="pending":
            p["pending_signed_minor"]+=a;p["pending_count"]+=1;continue
        p["raw_booked_signed_minor"]+=a;p["raw_booked_in_minor"]+=max(a,0);p["raw_booked_out_minor"]+=max(-a,0)
        if r["classification_status"]=="review":
            p["review_signed_minor"]+=a;p["review_in_minor"]+=max(a,0);p["review_out_minor"]+=max(-a,0);p["review_count"]+=1;continue
        if r["classification_status"] not in COMPLETE:continue
        kind=r["category_type"]
        add(p["categories"][r["category"]],a)
        if kind=="income":p["ordinary_income_minor"]+=a
        elif kind=="expense":p["ordinary_expense_minor"]+=max(-a,0)
        elif kind=="refund":p["refunds_minor"]+=a
        else:add(p["nonordinary"][kind],a)
    out={}
    for (period,currency),p in sorted(by.items()):
        p["ordinary_net_before_refunds_minor"]=p["ordinary_income_minor"]-p["ordinary_expense_minor"]
        p["ordinary_totals_provisional"]=p["review_count"]>0
        out.setdefault(period,{})[currency]=p
    return out
def run(config_path):
    base=config_path.resolve().parent
    cfg=validate_manifest(load_json(config_path))
    cats=validate_catalog(load_json(base/required_str(cfg.get("categories"),"categories path")))
    shared=validate_rules(load_json(base/required_str(cfg.get("community_rules"),"community rules path")),cats,"community")
    local=validate_rules(load_json(base/cfg["local_rules"]),cats,"local") if cfg.get("local_rules") else []
    mapping=expect_dict(cfg.get("export_category_map",{}),"export category map")
    for key,cat in mapping.items():
        if not key.strip() or cat not in cats or cats[cat]["type"] in {"group","unassigned"}:fail("Invalid export category mapping")
    rows=[];errors=[]
    for src in cfg["sources"]:
        r,e=source_rows(src,base,cfg["currency_minor_units"]);rows.extend(r);errors.extend(e)
    classify(rows,cats,shared+local,mapping,cfg.get("transfer_window_days",3))
    counts=dict(sorted(Counter(r["classification_status"] for r in rows).items()))
    incomplete=bool(errors or counts.get("parse_error"))
    periods=totals(rows)
    if incomplete:
        for record in periods.values():
            for value in record.values():value["ordinary_totals_provisional"]=True
    report={"schema":1,"private_report":True,"note":"Raw data retained locally. Categories are not tax evidence. Booked raw sums include suspected duplicates; ordinary sums exclude review, pending, transfers and capital movements. No cross-currency totals.","records_seen":len(rows),"counts":counts,"source_errors":errors,"incomplete_import":incomplete,"currency_minor_units":cfg["currency_minor_units"],"periods":periods,"rows":rows}
    return report,2 if incomplete else 1 if counts.get("review") else 0
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    args=p.parse_args(argv)
    try:
        report,status=run(args.manifest)
        fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write("\n")
        print(json.dumps({"records_seen":report["records_seen"],"counts":report["counts"],"incomplete_import":report["incomplete_import"]},ensure_ascii=False))
        return status
    except (Invalid,OSError,ValueError,TypeError,KeyError) as exc:
        print("Input/configuration/output error; verify private mapping and use a new output file.",file=sys.stderr)
        return 2
if __name__=="__main__":raise SystemExit(main())
