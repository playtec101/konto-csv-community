import csv, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
import konto_csv as k
HERE=Path(__file__).resolve().parent

class KitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        for f in ["categories.json","community-rules.json","manifest.example.json"]:
            shutil.copyfile(HERE/f,self.base/f)
        shutil.copytree(HERE/"fixtures",self.base/"fixtures")
        self.path=self.base/"manifest.example.json"
        self.cfg=json.loads(self.path.read_text())
    def tearDown(self):self.temp.cleanup()
    def save(self):self.path.write_text(json.dumps(self.cfg,ensure_ascii=False),encoding="utf-8")
    def runkit(self):self.save();return k.run(self.path)
    def append(self,which,rows):
        with (self.base/"fixtures"/(which+".csv")).open("a",encoding="utf-8",newline="") as f:csv.writer(f,delimiter=";").writerows(rows)
    def row(self,text,amount="-1,23",day="21.01.2026",currency="EUR",category="Beispiel Gebühren",status="gebucht",bank="DEMO-X",group="",doc="",statement=""):
        return [day,"",amount,currency,text,category,status,bank,group,doc,statement]
    def byid(self,report,bank):
        return [r for r in report["rows"] if r.get("bank_id")==bank]
    def test_exact_amounts_and_currency_precision(self):
        for s,d,g,p,sign,want in [("1.234,56",",",".",2,"inflow_positive",123456),("-0,01",",",None,2,"inflow_positive",-1),("12.34",".",None,2,"outflow_positive",-1234),("-12.34",".",None,2,"outflow_positive",1234),("400",",",None,0,"inflow_positive",400),("1,234",",",None,3,"inflow_positive",1234),("-0,00",",",None,2,"inflow_positive",0)]:
            self.assertEqual(k.minor_amount(s,d,g,p,sign),want)
        for s,d,g,p in [("1.23,45",",",".",2),("1,234",",",None,2),("abc",",",None,2),("1e3",".",None,2),("1,00",",",None,0),("1.234,56",".",None,2)]:
            with self.assertRaises(k.Invalid):k.minor_amount(s,d,g,p,"inflow_positive")
        self.assertEqual(k.display(-1234,3),"-1.234")
    def test_reproducible_period_currency_and_category_totals(self):
        r,status=self.runkit();self.assertEqual(status,1)
        self.assertEqual(r["records_seen"],20);self.assertEqual(sum(r["counts"].values()),20);self.assertFalse(r["incomplete_import"])
        jan=r["periods"]["2026-01"];eur=jan["EUR"]
        self.assertEqual(eur["ordinary_income_minor"],100000)
        self.assertEqual(eur["ordinary_expense_minor"],16523)
        self.assertEqual(eur["refunds_minor"],500)
        self.assertEqual(eur["raw_booked_signed_minor"],76177)
        self.assertEqual(eur["pending_signed_minor"],-999)
        self.assertEqual(eur["review_signed_minor"],-300)
        self.assertEqual(eur["review_count"],1)
        self.assertTrue(eur["ordinary_totals_provisional"])
        self.assertEqual(eur["categories"]["groceries"]["signed_minor"],-3734)
        self.assertEqual(eur["nonordinary"]["principal"]["out_minor"],5500)
        self.assertEqual(eur["nonordinary"]["investment"]["out_minor"],2000)
        self.assertEqual(jan["USD"]["ordinary_expense_minor"],400)
        self.assertEqual(r["periods"]["2026-02"]["EUR"]["ordinary_expense_minor"],500)
        self.assertEqual(self.runkit()[0],r)
    def test_explicit_rule_precedes_export_category(self):
        r,_=self.runkit();row=self.byid(r,"DEMO-G3")[0]
        self.assertEqual(row["category"],"groceries");self.assertEqual(row["original_category"],"Beispiel Unklar")
        self.assertEqual(row["category_source"],"explicit_rule")
        self.assertEqual(row["document_ref"],"LOKALES-DEMO-DOK")
        self.assertEqual(row["raw_fields"][5],"Beispiel Unklar")
        self.assertEqual(self.byid(r,"DEMO-G9")[0]["category_source"],"export_unique_key")
    def test_pending_and_refund(self):
        r,_=self.runkit()
        self.assertEqual(self.byid(r,"DEMO-G10")[0]["classification_status"],"pending")
        self.assertEqual(self.byid(r,"DEMO-C3")[0]["category_type"],"refund")
        self.assertEqual(r["periods"]["2026-01"]["EUR"]["ordinary_income_minor"],100000)
    def test_transfers_and_card_settlement(self):
        r,_=self.runkit()
        a=self.byid(r,"DEMO-G4")[0];b=self.byid(r,"DEMO-S1")[0]
        self.assertEqual(a["classification_status"],"reconciled_transfer")
        self.assertEqual(a["counterpart_row_id"],b["row_id"])
        self.assertEqual(b["counterpart_row_id"],a["row_id"])
        c=self.byid(r,"DEMO-G5")[0];d=self.byid(r,"DEMO-C4")[0]
        self.assertEqual(c["reconciliation"],"matched_explicit_reference")
        self.assertEqual(d["classification_status"],"reconciled_transfer")
        self.assertEqual(d["statement_reconciliation"]["status"],"matched_exact_detail_net")
        self.assertEqual(len(d["statement_reconciliation"]["detail_row_ids"]),3)
        self.assertEqual(self.byid(r,"DEMO-G11")[0]["reconciliation"],"unresolved")
        self.assertEqual(r["periods"]["2026-01"]["EUR"]["nonordinary"]["card_settlement"]["signed_minor"],0)
        self.assertEqual(r["periods"]["2026-01"]["EUR"]["nonordinary"]["card_settlement"]["count"],2)
    def test_duplicate_reference_and_fingerprint_preserved(self):
        self.append("giro",[self.row("DEMO DUP ID",bank="DEMO-G3"),self.row("DEMO FP",day="22.01.2026",bank=""),self.row("DEMO FP",day="22.01.2026",bank="")])
        r,_=self.runkit();self.assertEqual(r["records_seen"],23)
        self.assertEqual(len(self.byid(r,"DEMO-G3")),2)
        self.assertTrue(all(x["classification_status"]=="review" for x in self.byid(r,"DEMO-G3")))
        fp=[x for x in r["rows"] if x.get("text")=="DEMO FP"]
        self.assertEqual(len(fp),2);self.assertTrue(all(x["classification_status"]=="review" for x in fp))
    def test_ambiguous_unique_key_and_empty_category(self):
        self.append("giro",[self.row("DEMO FIRST",bank="X-A"),self.row("DEMO SECOND",bank="X-B"),self.row("DEMO EMPTY",day="22.01.2026",bank="X-C",category="")])
        r,_=self.runkit()
        for bid in ("X-A","X-B","X-C"):self.assertEqual(self.byid(r,bid)[0]["classification_status"],"review")
        self.assertIn("Ambiguous",self.byid(r,"X-A")[0]["review_reasons"][0])
    def test_equal_priority_conflict_does_not_hide_local_or_shared(self):
        local={"schema":1,"rules":[{"rule_id":"local.conflict","priority":100,"enabled":True,"account":"DEMO-GIRO","role":"giro","direction":"out","text_all":["BEISPIEL SUPERMARKT"],"text_any":[],"category":"leisure","comment":"Synthetic conflict","tests":[{"account":"DEMO-GIRO","role":"giro","direction":"out","text":"BEISPIEL SUPERMARKT","match":True},{"account":"DEMO-OTHER","role":"giro","direction":"out","text":"BEISPIEL SUPERMARKT","match":False}]}]}
        (self.base/"local.json").write_text(json.dumps(local));self.cfg["local_rules"]="local.json"
        r,_=self.runkit();row=self.byid(r,"DEMO-G3")[0]
        self.assertEqual(row["classification_status"],"review");self.assertEqual(len(row["rule_ids"]),2)
    def test_bad_rows_remain_and_all_totals_provisional(self):
        self.append("giro",[self.row("DEMO BAD AMOUNT",amount="1,234",bank="M1"),self.row("DEMO BAD DATE",day="31.02.2026",bank="M2"),self.row("DEMO BAD CURRENCY",currency="ZZZ",bank="M3"),self.row("DEMO BAD STATUS",status="unclear",bank="M4"),["short","row"]])
        r,status=self.runkit();self.assertEqual(status,2);self.assertTrue(r["incomplete_import"]);self.assertEqual(r["counts"]["parse_error"],5);self.assertEqual(r["records_seen"],25)
        self.assertTrue(r["periods"]["2026-02"]["EUR"]["ordinary_totals_provisional"])
        self.assertTrue(all(x["raw_fields"] for x in r["rows"] if x["classification_status"]=="parse_error"))
    def test_invalid_csv_header_and_truncated_quote(self):
        (self.base/"fixtures"/"savings.csv").write_text("wrong;header\nfoo;bar\n",encoding="utf-8")
        with (self.base/"fixtures"/"giro.csv").open("a",encoding="utf-8") as f:f.write('"unterminated')
        r,status=self.runkit();self.assertEqual(status,2);self.assertEqual(len(r["source_errors"]),2);self.assertTrue(r["incomplete_import"])
        self.assertEqual(r["records_seen"],19)
    def test_reconciliation_refuses_wrong_group_currency_and_date(self):
        # A third booked row invalidates the previously valid internal pair.
        self.append("giro",[self.row("BEISPIEL EIGENE UMBUCHUNG",amount="-50,00",bank="R1",group="DEMO-TRANSFER"),self.row("BEISPIEL EIGENE UMBUCHUNG",amount="-8,00",bank="R2",group="DEMO-DATE"),self.row("BEISPIEL EIGENE UMBUCHUNG",amount="-6,00",bank="R3",group="DEMO-CURRENCY")])
        self.append("savings",[self.row("BEISPIEL EIGENE UMBUCHUNG",amount="8,00",day="01.02.2026",bank="R4",group="DEMO-DATE"),self.row("BEISPIEL EIGENE UMBUCHUNG",amount="6,00",currency="USD",bank="R5",group="DEMO-CURRENCY")])
        r,_=self.runkit()
        for bid in ("DEMO-G4","DEMO-S1","R1","R2","R3","R4","R5"):self.assertEqual(self.byid(r,bid)[0]["classification_status"],"review")
    def test_card_pair_without_complete_statement_not_reconciled(self):
        p=self.base/"fixtures"/"credit_card.csv"
        lines=p.read_text(encoding="utf-8").splitlines()
        p.write_text("\n".join(l for l in lines if "DEMO-C2" not in l)+"\n",encoding="utf-8")
        r,_=self.runkit()
        for bid in ("DEMO-G5","DEMO-C4"):
            row=self.byid(r,bid)[0]
            self.assertEqual(row["classification_status"],"review")
            self.assertIn("individual card statement postings incomplete",row["review_reasons"][-1])
            self.assertIn("counterpart_row_id",row)
        self.assertEqual(self.byid(r,"DEMO-C1")[0]["classification_status"],"categorized")
    def test_reconciliation_marker_on_ordinary_booking_fails_closed(self):
        self.append("giro",[self.row("BEISPIEL SUPERMARKT",bank="R-ORD",group="UNVERIFIED")])
        r,_=self.runkit()
        self.assertEqual(self.byid(r,"R-ORD")[0]["classification_status"],"review")
    def test_explicit_reversed_account_sign(self):
        old,_=self.runkit();p=self.base/"fixtures"/"savings.csv"
        p.write_text(p.read_text(encoding="utf-8").replace(";50,00;EUR;",";-50,00;EUR;"),encoding="utf-8")
        self.cfg["sources"][2]["sign"]="outflow_positive"
        new,_=self.runkit()
        self.assertEqual(new["periods"],old["periods"])
        self.assertEqual(self.byid(new,"DEMO-S1")[0]["amount_minor"],5000)

    def test_manifest_validation(self):
        self.cfg["sources"][0]["columns"].pop("amount")
        with self.assertRaises(k.Invalid):self.runkit()
    def test_rule_cases_and_privacy_boundary(self):
        doc=json.loads((self.base/"community-rules.json").read_text())
        doc["rules"][0]["account"]="ILLEGAL-COMMUNITY-ACCOUNT"
        (self.base/"community-rules.json").write_text(json.dumps(doc))
        with self.assertRaises(k.Invalid):self.runkit()
    def test_cli_no_overwrite_and_input_unchanged(self):
        self.save();before={p:p.read_bytes() for p in (self.base/"fixtures").glob("*.csv")}
        out=self.base/"private-report.json"
        cmd=[sys.executable,"-B",str(HERE/"konto_csv.py"),"--manifest",str(self.path),"--output",str(out)]
        p=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(p.returncode,1)
        content=out.read_bytes()
        p2=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(p2.returncode,2);self.assertEqual(out.read_bytes(),content)
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        if os.name=="posix":self.assertEqual(out.stat().st_mode&0o077,0)

if __name__=="__main__":unittest.main(verbosity=2)
