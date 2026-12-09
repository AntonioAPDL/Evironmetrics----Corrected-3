"""Failure checks for an additive, causally calibrated EMOS publication layer."""
import copy
import csv
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import active_publication
import compact_publication as compact
import promote_emos_comparisons as emos


class EmosPromotionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def write(self,name,rows):
        path=self.root/name
        if name.endswith(".gz"):
            with gzip.open(path,"wt",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        else:
            emos.write(path,rows)

    def fit_fixture(self):
        from scipy.stats import truncnorm
        parameters=[];diagnostics=[];pairs=[];grids={}
        values=list(zip((i/2001 for i in range(1,2001)),truncnorm.ppf([i/2001 for i in range(1,2001)],-2,float("inf"),loc=1,scale=.5)))
        for o,m,lead in sorted(emos.expected_cases()):
            cutoff=date.fromisoformat(f"{o[:4]}-{o[4:6]}-{o[6:8]}")
            common=dict(cutoff_date=cutoff.isoformat(),model=m,lead_day=lead)
            selected=[]
            for i in range(100):
                issue=cutoff-timedelta(days=lead+i)
                selected.append(dict(**common,pair_id=f"{o}_{lead}_{i}",issue_date=issue.isoformat(),target_date=(issue+timedelta(days=lead)).isoformat(),
                                     nwm_family="nwm2.1",glofas_family="glofas3",m_N=.8,v_N=.1,n_N=7,m_G=.9,v_G=.2,n_G=51,observed=.7))
            pairs.extend(selected)
            parameters.append(dict(**common,a=1,b_G=0,b_N=0,c=.25,d_G=0,d_N=0,training_mean_analytic_crps=.5,selected_start=1,
                                   projected_gradient=0,projected_gradient_raw=0,active_bounds="",design_rank=4,design_columns=4,
                                   forecast_mu=1,forecast_sigma=.5))
            diagnostics.append(dict(**common,training_cases=100,first_issue_date=selected[-1]["issue_date"],last_issue_date=selected[0]["issue_date"],
                                    first_target_date=selected[-1]["target_date"],last_target_date=selected[0]["target_date"],nwm_family="nwm2.1",glofas_family="glofas3",
                                    converged_starts=4,attempted_starts=4,selected_objective=.5))
            grids[o,m,lead]=values
        self.write("parameters.csv",parameters);self.write("training_diagnostics.csv",diagnostics);self.write("training_pairs.csv.gz",pairs)
        return grids

    def test_eight_day_support_is_explicit(self):
        self.assertEqual(len(compact.model_horizon_keys()),27)
        keys=compact.model_horizon_keys(compact.ALL_METHODS)
        self.assertEqual(len(keys),29)
        for method in (*emos.METHODS,"RAW-NWS"):
            self.assertIn((method,8),keys);self.assertNotIn((method,28),keys)

    def test_parent_rows_and_columns_are_preserved(self):
        old=[dict(model="N-U-T1",score="0.01000000000000001")]
        new=[dict(model="EMOS-NWM",score=".02")]
        self.assertEqual(emos.append_preserved(old,new,"test")[:1],old)
        for bad in ([dict(model="N-U-T1",score=".03")],[dict(model="EMOS-NWM",another=".02")]):
            with self.assertRaises(ValueError):emos.append_preserved(old,bad,"test")

    def test_expanded_tables_keep_new_methods_out_of_long_horizon_and_highlight_them(self):
        article=Path(__file__).resolve().parents[1]
        data=compact.load(article,refresh_sources=True)
        data["methods"]=compact.ALL_METHODS
        for method in emos.METHODS:
            for key,row in list(data["aggregate"].items()):
                if key == ("EMOS-GLOFAS",8):data["aggregate"][method,8]=dict(row,model=method)
            for field in ("origins","scores","intervals"):
                for key,row in list(data[field].items()):
                    if "EMOS-GLOFAS" in key and key[-1] == 8:
                        replacement=tuple(method if value=="EMOS-GLOFAS" else value for value in key)
                        data[field][replacement]=dict(row)
        if not data["calibration"]:
            rows=emos.read(article/"artifacts/gaussian_refit_revision/diagnostics/results/calibration_summary.csv")
            data["calibration"]={(r["score_scale"],r["origin_or_pool"],r["model_id"],int(r["horizon_days"]),float(r["tau"])):r for r in rows}
        for method in emos.METHODS:
            for key,row in list(data["calibration"].items()):
                if key[2] == "EMOS-GLOFAS" and key[3] == 8:
                    data["calibration"][key[:2]+(method,)+key[3:]]=dict(row)
        data["aggregate"]["EMOS-NWM",8].update(mean_crps="0.00001",crpss="0.99999")
        outputs=compact.render_tables(data)
        aggregate=outputs[compact.TABLE_DIR+"/main_aggregate.tex"].decode()
        self.assertIn(r"NWM EMOS & --- & --- & \textbf{0.00001} & \textbf{0.99999}",aggregate)
        origins=outputs[compact.TABLE_DIR+"/si_origin_crps.tex"].decode()
        long=origins.split("% horizon_days=28",1)[1].split("% horizon_days=8",1)[0]
        self.assertNotIn("NWM EMOS &",long);self.assertNotIn("Multimodel EMOS &",long)
        short=outputs[compact.TABLE_DIR+"/si_eight_day_quantile_loss.tex"].decode()
        self.assertIn("NWM EMOS &",short);self.assertIn("Multimodel EMOS &",short)
        self.assertIn("40 daily cases",short)

    def test_valid_training_proof_and_fitted_distribution(self):
        grids=self.fit_fixture()
        emos.validate_fit_evidence(self.root,grids)

    def test_future_or_wrong_lead_training_target_is_rejected(self):
        grids=self.fit_fixture();pairs=emos.read(self.root/"training_pairs.csv.gz")
        pairs[0]["target_date"]="2025-01-01";self.write("training_pairs.csv.gz",pairs)
        with self.assertRaisesRegex(ValueError,"Ineligible EMOS training date"):
            emos.validate_fit_evidence(self.root,grids)

    def test_duplicate_training_issue_is_rejected(self):
        grids=self.fit_fixture();pairs=emos.read(self.root/"training_pairs.csv.gz")
        pairs[1]["issue_date"]=pairs[0]["issue_date"];self.write("training_pairs.csv.gz",pairs)
        with self.assertRaisesRegex(ValueError,"Duplicate EMOS training issue"):
            emos.validate_fit_evidence(self.root,grids)

    def test_calibration_version_mismatch_is_rejected(self):
        grids=self.fit_fixture();pairs=emos.read(self.root/"training_pairs.csv.gz")
        pairs[0]["nwm_family"]="wrong";self.write("training_pairs.csv.gz",pairs)
        with self.assertRaisesRegex(ValueError,"NWM calibration version"):
            emos.validate_fit_evidence(self.root,grids)

    def test_incomplete_fit_population_is_rejected(self):
        grids=self.fit_fixture();parameters=emos.read(self.root/"parameters.csv")
        self.write("parameters.csv",parameters[:-1])
        with self.assertRaisesRegex(ValueError,"Incomplete or unexpected EMOS parameters"):
            emos.validate_fit_evidence(self.root,grids)

    def test_nwm_only_cannot_gain_a_glofas_predictor(self):
        grids=self.fit_fixture();parameters=emos.read(self.root/"parameters.csv")
        next(r for r in parameters if r["model"]=="EMOS-NWM")["b_G"]=".1";self.write("parameters.csv",parameters)
        with self.assertRaisesRegex(ValueError,"NWM-only EMOS contains"):
            emos.validate_fit_evidence(self.root,grids)

    def test_grid_is_bound_to_fitted_distribution(self):
        grids=self.fit_fixture();key=sorted(grids)[0]
        changed=copy.deepcopy(grids);changed[key][999]=(changed[key][999][0],1.8)
        with self.assertRaisesRegex(ValueError,"predictive grid differs"):
            emos.validate_fit_evidence(self.root,changed)

    def test_successor_dispatch_and_unknown_authority_fail_closed(self):
        path=self.root/"config/publication_authority.json";path.parent.mkdir()
        path.write_text(json.dumps(dict(kind=emos.KIND)))
        with mock.patch.object(active_publication.subprocess,"run") as run:
            active_publication.refresh_active_authority(self.root,check=True)
            self.assertIn("promote_emos_comparisons.py",run.call_args_list[0].args[0][2])
            self.assertIn("--check-sources",run.call_args_list[0].args[0])
        path.write_text("{}")
        with self.assertRaisesRegex(ValueError,"Unknown current scientific authority"):
            active_publication.refresh_active_authority(self.root)

    def test_parent_validation_requires_explicit_bound_historical_presentation(self):
        base=self.root/"successor";base.mkdir()
        parent=dict(kind="gaussian_correctness_refit",manifest_sha256="bound",bundle="parent")
        (base/"parent_authority.json").write_text(json.dumps(parent))
        with mock.patch.object(emos.gaussian,"check") as check:
            self.assertEqual(emos.check_parent(self.root,base),parent)
            check.assert_called_once_with(self.root,check_tables=False,authority=parent,presentation_root=base/"parent_presentation")

    def test_portable_review_keeps_fitting_definitions_and_receipts_bound(self):
        article=Path(__file__).resolve().parents[1]
        source=article/emos.BASE
        for folder in ("portable_replay","independent_review"):
            shutil.copytree(source/folder,self.root/folder)
        (self.root/"source_export").mkdir()
        for name in ("source_manifest.json","source_manifest.csv","SHA256SUMS.csv","parameters.csv","training_pairs.csv.gz"):
            shutil.copyfile(source/"source_export"/name,self.root/"source_export"/name)
        emos.validate_retained_reviews(self.root)
        p=self.root/"portable_replay/R/environmetrics/emos_comparison_helpers.R"
        p.write_bytes(p.read_bytes()+b"\n# changed statistical helper\n")
        with self.assertRaisesRegex(ValueError,"Portable EMOS replay source changed"):
            emos.validate_retained_reviews(self.root)


if __name__=="__main__":unittest.main()
