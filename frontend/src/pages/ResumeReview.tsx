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
interface Source { id?: string; text: string; context?: string; technologies?: string }
interface Action { priority?: string; reason?: string; title: string; advice: string; source?: Source; jd?: string; rewrite?: string }
interface Requirement {
    label: string;
    priority: string;
    status: 'matched' | 'partial' | 'missing' | 'unclear';
    basis?: 'work' | 'knowledge' | 'credential' | 'duration';
    advice?: string;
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
interface Coverage { total: number; matched: number; partial: number; missing: number; earned: number; possible: number }
interface Scan {
    overview?: {confidence: string; reasons: string[]; assessment: string};
    dimensions?: {key: string; label: string; weight: number; earned: number; score: number; count: number}[];
    comparison_ticket?: string;
    breakdown?: {required: Coverage; preferred: Coverage};
    vacancy?: {role?: string; company?: string; workplace_type?: string; location?: string; experience?: string};
    unreviewed?: string[];
    parsing_checks?: {label: string; found: boolean; detail: string}[];
    status?: string;
    retry_at?: number;
    note?: string;
    quality: Health;
    score: number | null;
    estimate?: number | null;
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

function sourceLabel(row: Source) {
    return [row.context, row.technologies].filter(Boolean).join(' · ');
}

function writingSummary({counts}: Health) {
    if (!counts.bullets) return 'No work or project bullets were recognized.';
    return counts.impact + ' of ' + counts.bullets + ' bullets describe a possible outcome. ' +
        counts.quantified + ' include possible measurements.';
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
        <div className="review-label">{action.priority || 'Suggestion'} · {index + 1}</div>
        <h4>{action.title}</h4>
        {action.jd && <p><strong>Job posting</strong> · {action.jd}</p>}
        {action.source?.context && <small>{sourceLabel(action.source)}</small>}
        {action.source && <blockquote>{action.source.text}</blockquote>}
        {action.reason && <p><strong>{action.reason}</strong></p>}
        <p>{action.advice}</p>
        {action.rewrite && <div className="review-rewrite">
            <p>{action.rewrite}</p>
            <button className="btn-outline" onClick={copy}>{copied ? <Check size={15}/> : <Copy size={15}/>}
                {copied ? 'Copied' : 'Copy rewrite'}</button>
        </div>}
    </article>;
}

const states = {matched: 'Supported', partial: 'Partial evidence', missing: 'No evidence found', unclear: 'Needs review'};

function downloadReport(scan: Scan) {
    const lines = [
        [scan.vacancy?.role, scan.vacancy?.company].filter(Boolean).join(' · ') || 'ATS Scanner',
        scan.score !== null ? 'Job match ' + scan.score + '% · ' + scan.rubric
            : scan.estimate != null ? 'Evidence estimate ' + scan.estimate + '% · Incomplete scan' : 'Partial review',
        scan.note || '', scan.overview?.assessment || '',
        ...(scan.overview ? ['Review confidence · ' + scan.overview.confidence, ...scan.overview.reasons] : []),
        ...(scan.dimensions || []).map(d => d.label + ' · ' + d.score + '% · Weight ' + d.weight + '%'),
        'Partial evidence earns half. Unclear criteria are excluded.', '',
        ...scan.actions.flatMap(a => [a.title, a.advice, a.rewrite || '', '']),
        'This is an estimate of documented evidence only.', '',
        ...scan.requirements.flatMap(row => [
            row.label + ' · ' + row.priority + ' · ' + states[row.status],
            'Posting — ' + row.jd_quote,
            row.evidence ? (sourceLabel(row.evidence) || 'Resume') + ' — ' + row.evidence.text : '',
            row.reason, row.advice || '', '',
        ]),
        ...(scan.unreviewed || []).map(line => 'Check manually — ' + line), '',
        'Writing and structure', writingSummary(scan.quality), ...scan.quality.red_flags,
        ...scan.quality.missing_critical_sections,
        ...(scan.parsing_checks || []).map(check => check.label + ' — ' + check.detail),
        ...scan.quality.suggestions.map(s => s.weak_point + '\n' + s.critique),
    ];
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([lines.join('\n')], {type: 'text/plain;charset=utf-8'}));
    link.download = 'ATS-review.txt';
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function MatchOverview({scan}: {scan: Scan}) {
    const {vacancy, breakdown, score} = scan;
    const value = score ?? scan.estimate ?? null;
    const estimated = score === null && value !== null;
    const color = estimated ? '#fbbf24' : '#5eead4';
    const details = [vacancy?.location, vacancy?.workplace_type, vacancy?.experience].filter(Boolean);
    return <section className="panel glass-panel scan-overview">
        <div className="scan-score">
            {value !== null && <div className="scan-dial" style={{background: 'conic-gradient(' + color + ' ' + value + '%, #24354b 0)'}}>
                <strong>{value}%</strong>
            </div>}
            <div>
                <div className="review-label">{estimated ? 'Evidence estimate' : score === null ? 'Partial review' : 'Job match'}</div>
                <h3>{[vacancy?.role, vacancy?.company].filter(Boolean).join(' · ') || 'Job requirements'}</h3>
                {details.length > 0 && <small>{details.join(' · ')}</small>}
                {value !== null && <p>{scan.overview ? 'Review confidence · ' + scan.overview.confidence
                    : scan.earned + ' of ' + scan.possible + ' weighted points'}</p>}
                {score === null && <p>{scan.note || 'A complete score is unavailable.'}{retryWhen(scan.retry_at)}</p>}
            </div>
        </div>
        {breakdown && <div className="scan-breakdown">
            {(['required', 'preferred'] as const).map(key => {
                const group = breakdown[key];
                return <div key={key}>
                    <div className="scan-split"><strong>{key === 'required' ? 'Required' : 'Preferred'}</strong>
                        <small>{group.total ? group.matched + ' of ' + group.total + ' supported' : 'No scored criteria'}</small>
                    </div>
                    {group.total > 0 && <>
                        <div className="scan-segments" aria-hidden="true">
                            {(['matched', 'partial', 'missing'] as const).map(status =>
                                <i className={status} key={status} style={{flexGrow: group[status]}}/>)}
                        </div>
                        <div className="scan-counts">
                            <span className="matched">{group.matched} supported</span>
                            <span className="partial">{group.partial} partial</span>
                            <span className="missing">{group.missing} missing</span>
                        </div>
                    </>}
                </div>;
            })}
        </div>}
        <p className="review-note scan-explain">{estimated
            ? 'Incomplete scan. This estimate covers only the criteria identified below. Check the posting for anything missing.'
            : score === null ? 'There is too little verified evidence for an overall estimate.'
            : 'This measures the evidence found in your resume. Each employer uses different screening criteria.'}</p>
    </section>;
}

function ScoreDetails({scan}: {scan: Scan}) {
    if (!scan.overview) return null;
    return <section className="panel glass-panel review-section scan-insights">
        <div>
            <div className="review-label">Recruiter perspective</div>
            <h3>What stands out</h3>
            <p>{scan.overview.assessment}</p>
            <details className="review-row">
                <summary><ChevronDown size={16}/>Why confidence is {scan.overview.confidence.toLowerCase()}</summary>
                <p>Confidence describes how much of the posting and resume could be checked. It does not predict interview chances.</p>
                {scan.overview.reasons.length ? <Notes items={scan.overview.reasons}/> :
                    <p>Multiple job requirements and resume bullets were readable, with no unresolved checks.</p>}
            </details>
        </div>
        {!!scan.dimensions?.length && <div>
            <div className="scan-split"><h3>Score breakdown</h3><small>Coverage</small></div>
            {scan.dimensions.map(d => <div className="scan-dimension" key={d.key}>
                <div className="scan-split"><span>{d.label} <small>· {d.weight}% weight</small></span>
                    <strong>{d.score}%</strong></div>
                <progress aria-label={d.label} value={d.score} max={100}/>
            </div>)}
            <small>Job criteria share 90 points. We redistribute the weight of absent categories. The final 10 points reflect section clarity, bullet length, openings and distinct wording.</small>
        </div>}
    </section>;
}

function EvidenceTable({scan}: {scan: Scan}) {
    const [filter, setFilter] = useState('all');
    const [query, setQuery] = useState('');
    const checks: Record<string, (row: Requirement) => boolean> = {
        all: () => true, required: r => r.priority === 'required' && ['partial', 'missing'].includes(r.status),
        missing: r => r.status === 'missing', partial: r => r.status === 'partial',
        matched: r => r.status === 'matched', unclear: r => r.status === 'unclear',
    };
    const visible = scan.requirements.filter(row => checks[filter](row) &&
        [row.label, row.jd_quote, row.evidence?.text, row.evidence?.technologies].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
        .sort((a, b) => (b.weight - b.points) - (a.weight - a.points) || b.weight - a.weight);
    const labels = {all: 'All', required: 'Required gaps', missing: 'Missing', partial: 'Partial', matched: 'Supported', unclear: 'Review'};
    const basis = {knowledge: 'Knowledge', work: 'Applied experience', credential: 'Credential', duration: 'Duration'};
    return <section className="panel glass-panel review-section" id="scan-evidence">
        <div className="review-head"><h3>Requirement evidence</h3>
            {!!scan.requirements.length && <input className="scan-search" type="search" aria-label="Search requirements and evidence"
                placeholder="Search skills or evidence" value={query} onChange={e => setQuery(e.target.value)}/>}
        </div>
        <p>Criteria share each category’s weight equally. Partial evidence earns half. Alternatives count once. Unclear criteria are excluded.</p>
        {scan.requirements.length > 0 && <div className="scan-filters" role="group" aria-label="Filter requirements">
            {Object.entries(labels).map(([key, label]) => <button key={key} type="button" aria-pressed={filter === key}
                onClick={() => setFilter(key)}>{label} <span>{scan.requirements.filter(checks[key]).length}</span></button>)}
        </div>}
        {!visible.length && <p>{scan.requirements.length ? 'No requirements match these filters.' : 'No specific criteria could be checked.'}</p>}
        {visible.map(row => <details className="review-row scan-row" key={row.jd_quote + row.label}>
            <summary><ChevronDown size={17}/><span><strong>{row.label}</strong>
                <small>{row.priority}{row.basis && ' · ' + basis[row.basis]}</small></span>
                <span className={'review-status ' + row.status}>{states[row.status]}</span>
                <strong>{row.weight ? Number(row.points.toFixed(2)) + ' / ' + Number(row.weight.toFixed(2)) : '—'}</strong>
            </summary>
            <div>
                <div className="scan-proof">
                    <div><div className="review-label">Job posting</div><p>{row.jd_quote}</p></div>
                    <div><div className="review-label">Your resume</div>
                        {row.evidence ? <><small>{sourceLabel(row.evidence)}</small><p>{row.evidence.text}</p></>
                            : <p>{row.basis === 'duration' ? scan.seniority_alignment.resume_yoe : 'No supporting quote available.'}</p>}
                    </div>
                </div>
                <p>{row.reason}</p>
                {row.advice && <p className="scan-advice">{row.advice}</p>}
            </div>
        </details>)}
        {!!scan.unreviewed?.length && <details className="review-row">
            <summary><ChevronDown size={17}/>Check manually ({scan.unreviewed.length})</summary>
            <Notes items={scan.unreviewed}/>
        </details>}
    </section>;
}

function ReportView({report, open}: {report: Report; open: (path: string) => void}) {
    const {scan, health, cached, charged} = report;
    const c = health.counts;
    const steps = scan ? scan.actions : health.suggestions.map(s => ({
        title: s.context, source: {text: s.weak_point}, advice: s.critique, rewrite: s.rewrite_suggestion
    }));
    const alerts = [...health.red_flags, ...health.missing_critical_sections];
    return <div className="review-output">
        <div className="review-head">
            <h2>{scan ? 'Your job match' : 'Your resume review'}</h2>
            <span>{cached ? 'Saved result · ' : ''}{charged ? charged + ' credits used' : 'No credits charged'}</span>
        </div>
        {scan ? <MatchOverview scan={scan}/> : <section className="review-metrics">
            <div className="panel glass-panel">
                <div className="review-label">{health.rubric}</div>
                <strong>{health.overall_score === null ? 'Unscored' : health.overall_score + ' / 100'}</strong>
                <p>{health.executive_summary}</p>
            </div>
        </section>}
        {scan && <div className="review-head scan-actions">
            <button className="btn-outline" onClick={() => downloadReport(scan)}>Save report (.txt)</button>
            <button className="btn-outline" onClick={() => document.getElementById('scan-evidence')?.scrollIntoView({block: 'start'})}>
                View evidence <ChevronDown size={16}/>
            </button>
            <button className="btn-premium" onClick={() => open('/ai-tailor')}>Tailor this resume <ArrowRight size={16}/></button>
        </div>}
        {scan?.comparison_ticket && <small>Choose Tailor this resume to compare the result against these same criteria for free within one hour. Standard tailoring credits apply.</small>}
        {scan && <ScoreDetails scan={scan}/>}
        {steps.length > 0 && <section><h3>{scan ? 'Priority improvements' : 'Where to start'}</h3>
            <div className="review-actions">{steps.map((a, i) => <ActionCard action={a} key={i} index={i}/>)}</div></section>}
        {alerts.length > 0 && <div className="review-alert"><strong>Check before applying</strong><Notes items={alerts}/></div>}
        {scan && <EvidenceTable scan={scan}/>}
        <section className="panel glass-panel review-section">
            <div className="review-head"><h3>Writing and structure</h3>
                {scan && <span>{c.bullets} bullets reviewed</span>}
            </div>
            {scan && <p>{writingSummary(health)}</p>}
            {scan?.parsing_checks?.length ? <div className="scan-readability">
                {scan.parsing_checks.map(check => <div key={check.label}>
                    <strong>{check.label}</strong>
                    <span className={'review-status ' + (check.found ? 'matched' : 'partial')}>
                        {check.found ? 'Detected' : 'Check text'}
                    </span>
                    <small>{check.detail}</small>
                </div>)}
            </div> : <p>Detected sections · {health.sections.join(', ') || 'Unclear'}</p>}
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
        <div className={scan ? "review-head scan-links" : "review-head"}>
            <button className="btn-outline" onClick={() => open(scan ? '/ats-xray' : '/ats-evaluator')}>{scan ? 'Free X-Ray' : 'Compare a job'} <ArrowRight size={16}/></button>
            <button className="btn-outline" onClick={() => open('/cover-letter')}>Open Cover Letter <ArrowRight size={16}/></button>
            {!scan && <button className="btn-premium" onClick={() => open('/ai-tailor')}>Open Resume Tailor <ArrowRight size={16}/></button>}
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
    const jobEdited = useRef(false);
    const lock = useRef(false);
    const output = useRef<HTMLDivElement>(null);
    const chosen = vault.find(r => r.id === selected);
    useEffect(() => {
        let active = true;
        async function load() {
            const { data: { session } } = await supabase.auth.getSession();
            if (!active || !session) return;
            const pending = takeReview(session.user.id, scanner ? '/ats-evaluator' : '/ats-xray');
            if (pending && !edited.current && !jobEdited.current) {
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
                    <PdfUploadButton structured extended={scanner} disabled={busy}
                        onTextExtracted={(text, notes, count) => source(text, '', notes, count)}/></div>
                {vault.length > 0 && <select className="premium-select" aria-label="Resume Vault" value={selected}
                    onChange={e => source(vault.find(r => r.id === e.target.value)?.resume_text || '', e.target.value)} disabled={busy}>
                    <option value="">Paste or upload a resume</option>
                    {vault.map((r, i) => <option key={r.id} value={r.id}>{r.resume_name || 'Resume ' + (i+1)}</option>)}
                </select>}
                <textarea id="review-resume" className="premium-textarea" placeholder="Paste text, drop TXT or JSON, or import a PDF."
                    value={resume} onDragOver={e => e.preventDefault()} onDrop={drop}
                    onChange={e => source(e.target.value, '', warnings, pages)} disabled={busy}/>
                {scanner && <small>Import PDF, DOCX, TXT, JSON or LaTeX · Up to 10 MB</small>}
                <small>{pages ? pages + ' page(s) · Check extracted reading order and links.' :
                    'Text only · File layout and embedded link checks are unavailable.'}</small>
                {chosen && <small>Changes here do not modify your saved resume.</small>}
                {!!warnings.length && <div className="review-alert"><Notes items={warnings}/>
                    <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>
                        I reviewed the extracted text and corrected any issues.</label>
                </div>}
            </section>
            {scanner && <section className="panel glass-panel">
                <div className="review-head"><label htmlFor="review-job"><Target size={20}/> Job description</label></div>
                <textarea id="review-job" className="premium-textarea" placeholder="Paste the complete posting, including required and preferred qualifications."
                    value={job} onChange={e => {jobEdited.current = true; setJob(e.target.value); setReport(undefined); setError('');}} disabled={busy}/>
                <small>Only redacted job criteria go to Gemini. Your resume is compared on our server.</small>
            </section>}
        </div>
        <div className="review-submit">
            <button className="btn-premium massive-btn" onClick={run} disabled={busy || !resume.trim() ||
                (scanner && !job.trim()) || (!!warnings.length && !confirmed)}>
                {busy ? 'Reviewing…' : scanner ? 'Scan resume · 2 credits' : 'Run free X-Ray'}
            </button>
            {scanner && <small>No charge for an incomplete scan. Reopen the same scored report within one hour for free.</small>}
            {error && <div role="alert" className="error-status">{error}</div>}
        </div>
        <div ref={output} className="review-anchor" aria-live="polite">{report && <ReportView report={report} open={path => {
            sendReview(report.owner, path, resume, job, pages, path === '/ai-tailor' ? report.scan?.comparison_ticket : undefined);
            navigate(path + (path !== '/ai-tailor' && params.get('preview') === '1' ? '?preview=1' : ''));
        }}/>}</div>
    </div></div>;
}
