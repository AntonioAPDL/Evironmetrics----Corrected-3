"""Independent exported-artifact audit: no model fitting or output replacement."""
from pathlib import Path
import hashlib,json,math,io,csv,subprocess,argparse
import numpy as np
import pandas as pd
from scipy.special import log_ndtr,ndtri_exp
from scipy.integrate import quad

ROOT=Path(__file__).resolve().parent
cli=argparse.ArgumentParser(description=__doc__)
cli.add_argument('--source-export',type=Path,default=ROOT/'fits_r01',help='Complete exported EMOS directory, including source_manifest.csv and its snapshots')
cli.add_argument('--output',type=Path,help='Optional new JSON receipt; existing files are never overwritten')
cli.add_argument('--verify-original-sources',action='store_true',help='Also require original external paths and hashes; unnecessary for a portable snapshot replay')
args=cli.parse_args()
FIT=args.source_export.resolve()
if args.output is not None and args.output.exists():raise FileExistsError(args.output)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
sources=pd.read_csv(FIT/'source_manifest.csv')
for rec in sources.to_dict('records'):
 if args.verify_original_sources:assert sha(rec['source_path'])==rec['sha256']
 rel=Path(rec['snapshot_relpath'])
 assert not rel.is_absolute() and '..' not in rel.parts
 assert sha(FIT/rel)==rec['sha256']
paths={r['role']:FIT/r['snapshot_relpath'] for r in sources.to_dict('records')}
config=json.loads(paths['configuration'].read_text())
nwm=pd.read_csv(paths['nwm_features']);nwm=nwm[nwm.eligible_declared_support.astype(str).str.lower()=='true']
glofas=pd.read_csv(paths['glofas_features']);history=pd.read_csv(paths['gauge_history']);truth=pd.read_csv(paths['gauge_verification'])
pars=pd.read_csv(FIT/'parameters.csv');pairs=pd.read_csv(FIT/'training_pairs.csv.gz');diag=pd.read_csv(FIT/'training_diagnostics.csv')
scores=pd.read_csv(FIT/'results/scores_per_case.csv')
assert len(pars)==80 and len(diag)==80 and not pars.duplicated(['cutoff_date','model','lead_day']).any()
family=lambda cutoff,product: ('NWM-2.0' if cutoff<'2021-04-20' else 'NWM-2.1') if product=='N' else ('GloFAS-2.x' if cutoff<'2021-05-26' else 'GloFAS-3.x')
def select(frame,origin,lead,product):
 return frame[(frame.lead_day==lead)&(frame.issue_date<origin)&(frame.target_date<=origin)&
              (frame.issue_date>=(pd.Timestamp(origin)-pd.Timedelta(days=365)).strftime('%Y-%m-%d'))&
              (frame.product_family==family(origin,product))]
def crps(y,mu,sigma):
 z=(y-mu)/sigma;lz=log_ndtr(mu/sigma)
 return sigma*(z*(1-2*np.exp(log_ndtr(-z)-lz))+2*np.exp(-.5*z*z-.5*np.log(2*np.pi)-lz)-np.exp(log_ndtr(np.sqrt(2)*mu/sigma)-2*lz)/np.sqrt(np.pi))
objective_errors=[];predictor_errors=[];quantile_errors=[];score_errors=[];training_counts=[]
for par in pars.to_dict('records'):
 origin,lead,model=par['cutoff_date'],par['lead_day'],par['model'];multi=model=='EMOS-MULTI'
 actual=pairs[(pairs.cutoff_date==origin)&(pairs.lead_day==lead)&(pairs.model==model)].copy()
 n=select(nwm,origin,lead,'N');expected=n[['issue_date','target_date','lead_day','ensemble_mean','ensemble_variance']].rename(columns={'ensemble_mean':'m_N','ensemble_variance':'v_N'})
 if multi:
  g=select(glofas,origin,lead,'G')
  expected=expected.merge(g[['issue_date','target_date','lead_day','ensemble_mean','ensemble_variance']].rename(columns={'ensemble_mean':'m_G','ensemble_variance':'v_G'}),on=['issue_date','target_date','lead_day'],validate='one_to_one')
 keys=['issue_date','target_date','lead_day'];a=actual.sort_values(keys);e=expected.sort_values(keys)
 assert a[keys].to_records(index=False).tolist()==e[keys].to_records(index=False).tolist()
 assert len(actual)>=100 and not actual.duplicated(keys).any()
 assert (actual.target_date<=origin).all() and (actual.issue_date<origin).all()
 assert (actual.nwm_family==family(origin,'N')).all() and (actual.n_N==7).all()
 for k in ['m_N','v_N']+(['m_G','v_G'] if multi else []):predictor_errors.append(np.max(abs(a[k].to_numpy()-e[k].to_numpy())))
 if multi:assert (actual.glofas_family==family(origin,'G')).all() and (actual.n_G==51).all()
 observed=history.set_index('date').loc[a.target_date,'Y'].to_numpy();assert np.max(abs(observed-a.observed.to_numpy()))<1e-12
 mu=par['a']+par['b_N']*a.m_N.to_numpy();variance=par['c']+par['d_N']*a.v_N.to_numpy()
 if multi:mu+=par['b_G']*a.m_G.to_numpy();variance+=par['d_G']*a.v_G.to_numpy()
 objective_errors.append(abs(float(np.mean(crps(observed,mu,np.sqrt(variance))))-par['training_mean_analytic_crps']))
 cn=nwm[(nwm.issue_date==origin)&(nwm.lead_day==lead)].iloc[0]
 cmu=par['a']+par['b_N']*cn.ensemble_mean;cv=par['c']+par['d_N']*cn.ensemble_variance
 if multi:
  cg=glofas[(glofas.issue_date==origin)&(glofas.lead_day==lead)].iloc[0]
  cmu+=par['b_G']*cg.ensemble_mean;cv+=par['d_G']*cg.ensemble_variance
 assert abs(cmu-par['forecast_mu'])<1e-12 and abs(math.sqrt(cv)-par['forecast_sigma'])<1e-12
 pred=pd.read_csv(FIT/'predictions'/f'{origin.replace("-","")}.csv.gz');pred=pred[(pred.model_id==model)&(pred.lead_day==lead)].sort_values('probability')
 z=pred.value_log1p_cms.to_numpy();p=pred.probability.to_numpy();assert len(z)==2000 and np.all(np.diff(z)>=0) and min(z)>=0
 q=cmu-math.sqrt(cv)*ndtri_exp(log_ndtr(cmu/math.sqrt(cv))+np.log1p(-p));quantile_errors.append(float(np.max(abs(z-q))))
 yrow=truth[truth.date==cn.target_date].iloc[0]
 for scale in ['log1p_cms','discharge_cms']:
  x=z if scale=='log1p_cms' else np.expm1(z);y=yrow.Y if scale=='log1p_cms' else yrow.discharge_cms
  ecdf=np.mean(abs(x-y))-np.dot(2*np.arange(1,2001)-2001,x-x[0])/2000**2
  grid=2*np.mean((y-x)*(p-(y<x)))
  rec=scores[(scores.model_id==model)&(scores.origin_date==origin)&(scores.lead_day==lead)&(scores.score_scale==scale)].iloc[0]
  score_errors.extend([abs(ecdf-rec.exact_ecdf_crps),abs(grid-rec.original_grid_formula_score)])
  assert abs(ecdf-rec.exact_ecdf_crps)<1e-7 and abs(grid-rec.original_grid_formula_score)<1e-7
 training_counts.append(len(actual))
assert max(objective_errors)<1e-10 and max(predictor_errors)<1e-12 and max(quantile_errors)<1e-10
# Check actual R analytic helper against an independent CDF integral.
code='source("'+str(paths['original_TN_helpers'])+'");mu<-c(-20,-8,-2,0,1,4,10);sig<-c(1,2,.5,1,.1,2,3);ys<-c(0,.1,1,2,4);x<-do.call(rbind,lapply(seq_along(mu),function(i)data.frame(mu=mu[i],sigma=sig[i],y=ys,analytic=c2_tn_crps(ys,mu[i],sig[i]))));write.table(x,stdout(),row.names=FALSE,sep=",",quote=FALSE)'
rows=list(csv.DictReader(io.StringIO(subprocess.check_output(['Rscript','--vanilla','-e',code],text=True))));quadrature_errors=[]
for r in rows:
 mu,sigma,y,analytic=[float(r[k]) for k in ['mu','sigma','y','analytic']];lz=log_ndtr(mu/sigma)
 cdf=lambda x:-math.expm1(log_ndtr(-(x-mu)/sigma)-lz)
 numeric=quad(lambda x:cdf(x)**2,0,y,epsabs=1e-11,epsrel=1e-11)[0]+quad(lambda x:(1-cdf(x))**2,y,math.inf,epsabs=1e-11,epsrel=1e-11)[0]
 quadrature_errors.append(abs(numeric-analytic))
assert max(quadrature_errors)<1e-10
# Fixed-parameter tail diagnostics only, never refitting or selecting settings.
tails=[]
for origin,lead,model in [('2021-01-23',5,'EMOS-NWM'),('2021-12-21',2,'EMOS-NWM'),('2022-12-25',6,'EMOS-NWM'),('2021-12-21',2,'EMOS-MULTI')]:
 par=pars[(pars.cutoff_date==origin)&(pars.lead_day==lead)&(pars.model==model)].iloc[0]
 tr=pairs[(pairs.cutoff_date==origin)&(pairs.lead_day==lead)&(pairs.model==model)]
 cn=nwm[(nwm.issue_date==origin)&(nwm.lead_day==lead)].iloc[0]
 obs=scores[(scores.origin_date==origin)&(scores.lead_day==lead)&(scores.model_id==model)&(scores.score_scale=='discharge_cms')].observed.iloc[0]
 mu,sigma=par.forecast_mu,par.forecast_sigma;lz=log_ndtr(mu/sigma);yo=math.log1p(obs)
 low=lambda z:math.exp(z)*(-math.expm1(log_ndtr(-(z-mu)/sigma)-lz))**2
 high=lambda z:math.exp(z+2*(log_ndtr(-(z-mu)/sigma)-lz))
 exact=quad(low,0,yo,epsabs=1e-7,epsrel=1e-9)[0]+quad(high,yo,math.inf,epsabs=1e-7,epsrel=1e-9)[0]
 grids=[]
 for n in [2000,20000,200000]:
  k=np.arange(1,n+1);p=k/(n+1);z=mu-sigma*ndtri_exp(lz+np.log1p(-p));x=np.expm1(z)
  ecdf=np.mean(abs(x-obs))-np.dot(2*k-n-1,x-x[0])/(n*n)
  grids.append({'grid_points':n,'exact_ECDF_CRPS':float(ecdf),'grid_check_loss':float(2*np.mean((obs-x)*(p-(obs<x)))),'largest_quantile_cms':float(max(x))})
 tails.append({'origin_date':origin,'lead_day':lead,'model':model,'mu':mu,'sigma':sigma,'c':par['c'],'d_N':par.d_N,'current_member_variance':cn.ensemble_variance,'training_member_variance_median_q95_max':np.quantile(tr.v_N,[.5,.95,1]).tolist(),'full_original_scale_TN_CRPS_CDF_integral':exact,'fixed_parameter_grids':grids})
report={'kind':'independent_exported_emos_statistical_review','status':'passed_with_reported_tail_limitation','fits_reviewed':80,'training_rows_reviewed':len(pairs),'minimum_training_cases':min(training_counts),'all_training_case_sets_reconstructed':True,'all_targets_mature_by_cutoff_date':True,'all_training_issues_precede_cutoff':True,'all_family_filters_match_current_origin':True,'all_portable_input_snapshot_hashes_match_source_manifest':True,'original_external_source_hashes_checked':args.verify_original_sources,'max_training_predictor_error':float(max(predictor_errors)),'max_training_objective_error':float(max(objective_errors)),'max_R_vs_scipy_quantile_error_log1p':float(max(quantile_errors)),'max_score_reconstruction_error':float(max(score_errors)),'independent_CDF_quadrature_cases':len(rows),'max_R_analytic_vs_CDF_integral_error':float(max(quadrature_errors)),'tail_diagnostics':tails,'tail_interpretation':'Large d_N learned from mostly tiny historical member variances produces broad log1p-scale TN forecasts for dispersed issue ensembles; exponentiation amplifies the upper tail. Reported 2000-point scores are exact for those finite ECDFs, not exact integrals for the continuous transformed distribution. Finer-grid diagnostics changed no model parameters, selected methods or article scores.','no_future_verification_outcomes_in_exported_training_pairs':True,'new_model_fits_started_by_this_review':0,'review_script':{'path':str(Path(__file__)),'sha256':sha(Path(__file__))},'source_manifest_sha256':sha(FIT/'source_manifest.csv'),'parameters_sha256':sha(FIT/'parameters.csv'),'training_pairs_sha256':sha(FIT/'training_pairs.csv.gz')}
report['source_export']=str(FIT)
if args.output is not None:
 with args.output.open('x') as handle:handle.write(json.dumps(report,indent=2,allow_nan=False)+'\n')
print(json.dumps({k:report[k] for k in ['status','fits_reviewed','training_rows_reviewed','minimum_training_cases','max_training_predictor_error','max_training_objective_error','max_R_vs_scipy_quantile_error_log1p','max_score_reconstruction_error','max_R_analytic_vs_CDF_integral_error']}))
