import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { retryWhen, sendReview, takeReview } from './reviewContext';
import { ArrowRight, Check, ChevronDown, Copy, FileText, ScanLine, Target } from 'lucide-react';
import PdfUploadButton from '../components/PdfUploadButton';
import { useToast } from '../components/Toast';
import { supabase } from '../supabaseClient';
import './ToolPages.css';
import './ResumeReview.css';

const api = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

interface SavedResume {
    id: string;
    resume_name: string;
    resume_text: string;
    tailor_source_version?: number;
}
interface Source { id?: string; text: string; context?: string }
interface Action { title: string; advice: string; source?: Source; jd?: string; rewrite?: string }
interface Requirement {
    label: string;
    priority: string;
    status: 'matched' | 'partial' | 'missing' | 'unclear';
    weight: number;
    points: number;
    jd_quote: string;
    evidence: Source | null;
    reason: string;
}
interface Health {
    overall_score: number | null;
    rubric: string;
    counts: {bullets: number; distinct: number; direct: number; concise: number; impact: number; quantified: number};
    executive_summary: string;
    key_strengths: string[];
    red_flags: string[];
    missing_critical_sections: string[];
    sections: string[];
    suggestions: {weak_point: string; context: string; critique: string; rewrite_suggestion: string}[];
}
interface Scan {
    status?: string;
    retry_at?: number;
    note?: string;
    quality: Health;
    score: number | null;
    earned: number;
    possible: number;
    rubric: string;
    requirements: Requirement[];
    actions: Action[];
    red_flags: string[];
    interview_danger_zones: {question: string; reasoning: string}[];
    seniority_alignment: {jd_required_yoe: string; resume_yoe: string; alignment_feedback: string};
    keyword_context_warnings: string[];
}
interface Report { health: Health; scan?: Scan; cached: boolean; charged: number; owner: string }

function Notes({items}: {items: string[]}) {
    return <ul>{Array.from(new Set(items)).map(item => <li key={item}>{item}</li>)}</ul>;
}

function ActionCard({action, index}: {action: Action; index: number}) {
    const [copied, setCopied] = useState(false);
    const { showToast } = useToast();
    async function copy() {
        try {
            await navigator.clipboard.writeText(action.rewrite || '');
            setCopied(true);
        } catch {
            showToast('Select and copy the suggested text manually.', 'warning');
        }
    }
    return <article className="review-action">
        <div className="review-label">Suggestion {index + 1}</div>
        <h4>{action.title}</h4>
        {action.jd && <p><strong>Job posting</strong> · {action.jd}</p>}
        {action.source?.context && <small>{action.source.context}</small>}
        {action.source && <blockquote>{action.source.text}</blockquote>}
        <p>{action.advice}</p>
        {action.rewrite && <div className="review-rewrite">
            <p>{action.rewrite}</p>
            <button className="btn-outline" onClick={copy}>{copied ? <Check size={15}/> : <Copy size={15}/>}
                {copied ? 'Copied' : 'Copy rewrite'}</button>
        </div>}
    </article>;
}

const states = {matched: 'Supported', partial: 'Partial evidence', missing: 'No evidence found', unclear: 'Needs review'};

function EvidenceTable({scan}: {scan: Scan}) {
    const [gaps, setGaps] = useState(false);
    const visible = scan.requirements.filter(row => !gaps || row.status !== 'matched');
    return <section className="panel glass-panel review-section">
        <div className="review-head"><h3>Job requirements</h3>
            <label><input type="checkbox" checked={gaps} onChange={e => setGaps(e.target.checked)}/> Show gaps only</label>
        </div>
        <p>Required items carry 3 points, preferences 1. Partial evidence earns half. Alternatives count once. Unclear items are excluded.</p>
        {!visible.length && <p>{gaps ? 'No gaps identified.' : 'Add specific responsibilities or qualifications to the job description.'}</p>}
        {visible.map((row, i) => <details className="review-row" key={row.jd_quote + row.label + i}>
            <summary><ChevronDown size={17}/><span><strong>{row.label}</strong><small>{row.priority}</small></span>
                <span className={'review-status ' + row.status}>{states[row.status]}</span>
                <strong>{row.weight ? row.points + ' / ' + row.weight : '—'}</strong>
            </summary>
            <div><p><strong>Job posting</strong> · {row.jd_quote}</p>
                {row.evidence && <><p><strong>{row.evidence.context}</strong></p>
                    <blockquote>{row.evidence.text}</blockquote></>}
                <p>{row.reason}</p></div>
        </details>)}
    </section>;
}

function ReportView({report, open}: {report: Report; open: (path: string) => void}) {
    const {scan, health, cached, charged} = report;
    const c = health.counts;
    const steps = scan ? scan.actions : health.suggestions.map(s => ({
        title: s.context, source: {text: s.weak_point}, advice: s.critique, rewrite: s.rewrite_suggestion
    }));
    const alerts = [...(scan?.red_flags || health.red_flags), ...health.missing_critical_sections];
    return <div className="review-output">
        <div className="review-head">
            <h2>{scan ? 'Your job match' : 'Your resume review'}</h2>
            <span>{cached ? 'Saved result · ' : ''}{charged ? charged + ' credits used' : 'No credits charged'}</span>
        </div>
        <section className="review-metrics">
            {scan && <div className="panel glass-panel">
                <div className="review-label">{scan.rubric}</div>
                <strong>{scan.status === 'local' ? 'Local review' : scan.score === null ? 'Insufficient evidence' : scan.score + '%'}</strong>
                <p>{scan.status === 'local' ? (scan.note || 'Gemini could not extract the job requirements.') + ' Only resume quality is available.' + retryWhen(scan.retry_at) :
                    scan.score === null ? 'Include clearer job requirements to get a score.' :
                    scan.earned + ' of ' + scan.possible + ' weighted points. This measures documented evidence only.'}</p>
            </div>}
            <div className="panel glass-panel">
                <div className="review-label">{health.rubric}</div>
                <strong>{health.overall_score === null ? 'Unscored' : health.overall_score + ' / 100'}</strong>
                <p>{health.executive_summary}</p>
            </div>
        </section>
        {scan && <p className="review-note">This estimate cannot predict hiring decisions. Compare scores only within the same rubric version.</p>}
        {steps.length > 0 && <section><h3>Where to start</h3>
            <div className="review-actions">{steps.map((a, i) => <ActionCard action={a} key={i} index={i}/>)}</div></section>}
        {alerts.length > 0 && <div className="review-alert"><strong>Check before applying</strong><Notes items={alerts}/></div>}
        {scan && scan.status !== 'local' && <EvidenceTable scan={scan}/>}
        <section className="panel glass-panel review-section">
            <h3>Writing and structure</h3>
            <p>Detected sections · {health.sections.join(', ') || 'Unclear'}</p>
            {c.bullets > 0 && <>
                {([['Under 39 words', c.concise], ['Direct openings', c.direct], ['Distinct wording', c.distinct]] as const)
                    .map(([label, n]) => <div className="review-bar" key={label}>
                        <span>{label}</span><progress value={n} max={c.bullets}/><span>{n} / {c.bullets}</span>
                    </div>)}
                <details className="review-row"><summary><ChevronDown size={17}/>Tasks and outcomes</summary>
                    <p>{c.impact} bullets have outcome language. {c.quantified} include possible measurements.
                    The other {c.bullets - c.impact} focus on tasks. Keep meaningful qualitative outcomes.</p>
                </details>
            </>}
            <Notes items={health.key_strengths}/>
            {scan && <>
                <details className="review-row"><summary><ChevronDown size={17}/>Experience and context</summary>
                    <p>Job posting · {scan.seniority_alignment.jd_required_yoe}</p>
                    <p>Resume · {scan.seniority_alignment.resume_yoe}</p>
                    <p>{scan.seniority_alignment.alignment_feedback}</p>
                    <Notes items={scan.keyword_context_warnings}/>
                </details>
                {scan.interview_danger_zones.length > 0 && <details className="review-row">
                    <summary><ChevronDown size={17}/>Interview preparation</summary>
                    {scan.interview_danger_zones.map((q, i) => <div key={i}><strong>{q.question}</strong><p>{q.reasoning}</p></div>)}
                </details>}
                {health.suggestions.length > 0 && <details className="review-row">
                    <summary><ChevronDown size={17}/>Bullet suggestions</summary>
                    {health.suggestions.map((s, i) => <ActionCard key={i} index={i} action={{
                        title: s.context, source: {text: s.weak_point}, advice: s.critique, rewrite: s.rewrite_suggestion
                    }}/>)}
                </details>}
            </>}
            <p className="review-note">Checks use extracted text. Font, margins and page geometry are outside this report.</p>
        </section>
        <div className="review-head">
            <button className="btn-outline" onClick={() => open(scan ? '/ats-xray' : '/ats-evaluator')}>{scan ? 'Free X-Ray' : 'Compare a job'} <ArrowRight size={16}/></button>
            <button className="btn-outline" onClick={() => open('/cover-letter')}>Open Cover Letter <ArrowRight size={16}/></button>
            <button className="btn-premium" onClick={() => open('/ai-tailor')}>Open Resume Tailor <ArrowRight size={16}/></button>
        </div>
    </div>;
}

export default function ResumeReview({mode}: {mode: 'scanner' | 'xray'}) {
    const scanner = mode === 'scanner';
    const navigate = useNavigate();
    const [params] = useSearchParams();
    const [vault, setVault] = useState<SavedResume[]>([]);
    const [selected, setSelected] = useState('');
    const [resume, setResume] = useState('');
    const [job, setJob] = useState('');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [report, setReport] = useState<Report>();
    const [warnings, setWarnings] = useState<string[]>([]);
    const [pages, setPages] = useState<number>();
    const [confirmed, setConfirmed] = useState(false);
    const edited = useRef(false);
    const lock = useRef(false);
    const output = useRef<HTMLDivElement>(null);
    const chosen = vault.find(r => r.id === selected);
    useEffect(() => {
        let active = true;
        async function load() {
            const { data: { session } } = await supabase.auth.getSession();
            if (!active || !session) return;
            const pending = takeReview(session.user.id, scanner ? '/ats-evaluator' : '/ats-xray');
            if (pending && !edited.current) {
                edited.current = true;
                setResume(pending.resume);
                setJob(pending.job);
                setPages(pending.pages);
            }
            const {data} = await axios.get(api + '/api/profile/resume', {
                headers: {Authorization: 'Bearer ' + session.access_token}
            });
            if (!active || !data.resumes?.length) return;
            setVault(data.resumes);
            if (!edited.current) {
                setSelected(data.resumes[0].id);
                setResume(data.resumes[0].resume_text);
            }
        }
        load().catch(() => { if (active) setError('Vault unavailable. You can still paste your resume.'); });
        return () => { active = false; };
    }, [scanner]);
    useEffect(() => {
        if (report) output.current?.scrollIntoView({behavior: 'smooth', block: 'start'});
    }, [report]);

    function source(text: string, id = '', notes: string[] = [], count?: number) {
        edited.current = true;
        setReport(undefined);
        setError('');
        setSelected(id);
        setResume(text);
        setWarnings(notes);
        setPages(count);
        setConfirmed(false);
    }
    async function drop(e: React.DragEvent<HTMLTextAreaElement>) {
        e.preventDefault();
        const file = e.dataTransfer.files[0];
        if (busy || !file) return;
        if (!/\.(txt|json)$/i.test(file.name) || file.size > 1000000) {
            setError('Drop a small TXT or JSON file, or use Import resume for PDF.');
            return;
        }
        source(await file.text());
    }
    async function run() {
        if (lock.current) return;
        lock.current = true;
        setBusy(true);
        setError('');
        setReport(undefined);
        try {
            const { data: { session } } = await supabase.auth.getSession();
            if (!session) { setError('Sign in to continue.'); return; }
            const payload = {resume_text: resume, source_revision: chosen ?
                chosen.id + '/' + (chosen.tailor_source_version ?? '') : undefined,
                job_description: scanner ? job : undefined};
            const {data} = await axios.post(api + (scanner ? '/api/ai/evaluate' : '/api/ai/ats-xray'), payload, {
                headers: {Authorization: 'Bearer ' + session.access_token, 'Idempotency-Key': crypto.randomUUID()},
                timeout: 65000
            });
            const result = scanner ? data.evaluation_result : data.xray_data;
            const health = scanner ? result?.quality : result;
            if (!health?.counts) { setError('This report version is unavailable. Refresh the page.'); return; }
            setReport({health, scan: scanner ? result : undefined, cached: result.cached, charged: result.charged_credits, owner: session.user.id});
        } catch (err) {
            const detail = axios.isAxiosError(err) && err.response?.data?.detail;
            setError(typeof detail === 'string' ? detail : 'Cannot retrieve this report. Review the inputs and retry.');
        } finally {
            setBusy(false);
            lock.current = false;
        }
    }

    return <div className="page-container"><div className="tool-page-container resume-review">
        <header className="tool-header">
            <div className="badge-neutral"><ScanLine size={16}/>{scanner ? 'Job-specific review' : 'Free · No Gemini calls'}</div>
            <h1 className="tool-header-title">{scanner ? 'ATS Scanner' : 'Resume X-Ray'}</h1>
            <p className="tool-header-subtitle">{scanner ? 'See which requirements your resume supports and what you can clarify.'
                : 'Check structure, repeated wording and bullet clarity without a job description.'}</p>
        </header>
        <div className={'review-inputs' + (scanner ? '' : ' review-single')}>
            <section className="panel glass-panel">
                <div className="review-head"><label htmlFor="review-resume"><FileText size={20}/> Your resume</label>
                    <PdfUploadButton structured disabled={busy}
                        onTextExtracted={(text, notes, count) => source(text, '', notes, count)}/></div>
                {vault.length > 0 && <select className="premium-select" aria-label="Resume Vault" value={selected}
                    onChange={e => source(vault.find(r => r.id === e.target.value)?.resume_text || '', e.target.value)} disabled={busy}>
                    <option value="">Paste or upload a resume</option>
                    {vault.map((r, i) => <option key={r.id} value={r.id}>{r.resume_name || 'Resume ' + (i+1)}</option>)}
                </select>}
                <textarea id="review-resume" className="premium-textarea" placeholder="Paste text, drop TXT or JSON, or import a PDF."
                    value={resume} onDragOver={e => e.preventDefault()} onDrop={drop}
                    onChange={e => source(e.target.value, '', warnings, pages)} disabled={busy}/>
                <small>{pages ? pages + ' PDF page(s) · Check extracted reading order and links.' :
                    'Text only · File layout and embedded link checks are unavailable.'}</small>
                {chosen && <small>Changes here do not modify your saved resume.</small>}
                {!!warnings.length && <div className="review-alert"><Notes items={warnings}/>
                    <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>
                        I reviewed the extracted text and corrected any issues.</label>
                </div>}
            </section>
            {scanner && <section className="panel glass-panel">
                <div className="review-head"><label htmlFor="review-job"><Target size={20}/> Job description</label></div>
                <textarea id="review-job" className="premium-textarea" placeholder="Include the role, responsibilities, requirements and preferences."
                    value={job} onChange={e => {setJob(e.target.value); setReport(undefined); setError('');}} disabled={busy}/>
                <small>Gemini extracts requirements from the job description. Resume matching runs on our server.</small>
            </section>}
        </div>
        <div className="review-submit">
            <button className="btn-premium massive-btn" onClick={run} disabled={busy || !resume.trim() ||
                (scanner && !job.trim()) || (!!warnings.length && !confirmed)}>
                {busy ? 'Reviewing…' : scanner ? 'Scan resume · 2 credits' : 'Run free X-Ray'}
            </button>
            {scanner && <small>Reopen the same report within one hour for free.</small>}
            {error && <div role="alert" className="error-status">{error}</div>}
        </div>
        <div ref={output} className="review-anchor" aria-live="polite">{report && <ReportView report={report} open={path => {
            sendReview(report.owner, path, resume, job, pages);
            navigate(path + (path !== '/ai-tailor' && params.get('preview') === '1' ? '?preview=1' : ''));
        }}/>}</div>
    </div></div>;
}
