import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { ArrowLeft, BriefcaseBusiness, Code2, Download, FileCheck2, FileText, LoaderCircle, Mail, RefreshCw, Sparkles, Upload } from 'lucide-react';
import { supabase } from '../supabaseClient';
import { takeReview } from './reviewContext';
import { useResumeVault } from './useResumeVault';
import ApplicationQuestions, { ApplicationDraft } from './ApplicationQuestions';
import LetterWorkspace from './LetterWorkspace';
import {matchingSource} from './matchingLetter';
import {JobContext, useCoverLetter} from './useCoverLetter';
import './ToolPages.css';
import './AiTailorPage.css';

const api = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';
const templates = {
    one_column: 'One column', classic: 'Classic', modern_line: 'Modern line',
    professional: 'Professional', elegant: 'Elegant', base_template: 'Traditional',
};
const lengths = { preserve: 'Preserve length', one_page: 'One page', two_page: 'Two pages', extended_cv: 'Extended CV' };
type Result = {
    resume_id?: string;
    letter_source?: string;
    job_context?: JobContext;
    job_id: string; latex_code: string; pdf_base64: string; warnings?: string[];
    charged_credits: number; profile_version?: number;
    mode?: string; cached?: boolean;
    accepted_edits?: number; skill_edits?: number; summary_accepted?: boolean;
};

interface Comparison {
    before: number;
    after: number | null;
    estimated: boolean;
    count: number;
    changes: {label: string; before: string; after: string; reason: string}[];
    original_dimensions: {label: string; key: string; score: number}[];
    dimensions: {label: string; key: string; score: number}[];
}

function MatchChange({comparison}: {comparison: Comparison}) {
    const {before, after, estimated, count, changes, original_dimensions, dimensions} = comparison;
    const delta = after === null ? null : after - before;
    const labels: Record<string, string> = {matched: 'Supported', missing: 'Missing', partial: 'Partial', unclear: 'Review'};
    return <div className="match-change glass-panel" aria-live="polite">
        <div>
            <strong>{estimated ? 'Estimated match' : 'Job match'} · {count} criteria</strong>
            <small>Same posting and weights · No comparison credits used</small>
        </div>
        <div className="match-scores">
            <span>Original <b>{before}%</b></span>
            <span>Tailored <b>{after === null ? 'Review' : after + '%'}</b></span>
            {delta !== null && <strong>{delta > 0 ? '+' : ''}{delta} pts</strong>}
        </div>
        {after === null && <p>A previously scored requirement could no longer be assessed. Check the extracted text before comparing.</p>}
        <details>
            <summary>See category scores and evidence changes ({changes.length})</summary>
            {dimensions.map(d => <p key={d.key}>{d.label} · {original_dimensions.find(o => o.key === d.key)?.score}% → {d.score}%</p>)}
            {changes.map((item, index) => <p key={index}><strong>{item.label}</strong> · {labels[item.before]} → {labels[item.after]}<br/>{item.reason}</p>)}
            {!changes.length && <p>Evidence coverage stayed the same. Clearer writing can still improve the resume.</p>}
        </details>
    </div>;
}

function retryTime(value?: string) {
    const now = Date.now();
    const time = value && /^\d+$/.test(value) ? now + Number(value) * 1000 : Date.parse(value || '');
    return Number.isFinite(time) ? time : now + 60000;
}

async function auth() {
    const { data: { session } } = await supabase.auth.getSession();
    if (!session) throw new Error('Please sign in again.');
    return { Authorization: 'Bearer ' + session.access_token };
}

function decode(encoded: string, type: string) {
    return new Blob([Uint8Array.from(atob(encoded), c => c.charCodeAt(0))], { type });
}

function download(file: Blob, extension: string) {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(file);
    link.download = 'Tailored_Resume.' + extension;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function WordCount({ text }: { text: string }) {
    const count = text.match(/\S+/g)?.length ?? 0;
    return <small>{count.toLocaleString()} {count === 1 ? 'word' : 'words'}</small>;
}

export default function AiTailorPage() {
    const workspace = useRef<HTMLDivElement>(null);
    const {resumes: saved, status: vaultStatus} = useResumeVault();
    const [selected, setSelected] = useState('');
    const [text, setText] = useState('');
    const [pages, setPages] = useState<number>();
    const [jd, setJd] = useState('');
    const [template, setTemplate] = useState('classic');
    const [layout, setLayout] = useState('preserve');
    const [busy, setBusy] = useState('');
    const [error, setError] = useState('');
    const [notice, setNotice] = useState('');
    const [result, setResult] = useState<Result>();
    const [baseline, setBaseline] = useState<{ticket: string; resume: string; job: string}>();
    const [comparison, setComparison] = useState<Comparison>();
    const [retryJob, setRetryJob] = useState('');
    const [limit, setLimit] = useState<{ until: number; message: string; daily: boolean }>();
    const [seconds, setSeconds] = useState(0);
    useEffect(() => {
        if (!limit) return;
        const tick = () => {
            const remaining = Math.max(0, Math.ceil((limit.until - Date.now()) / 1000));
            setSeconds(remaining);
            if (!remaining) setLimit(undefined);
        };
        tick();
        const timer = window.setInterval(tick, 1000);
        return () => window.clearInterval(timer);
    }, [limit]);
    const [latex, setLatex] = useState('');
    const [edited, setEdited] = useState(false);
    const [asking, setAsking] = useState(false);
    const [previewRevision, setPreviewRevision] = useState(0);
    const [preview, setPreview] = useState('');
    const cover = useCoverLetter();
    const dirty = !!result && latex !== result.latex_code;
    useEffect(() => {
        if (result?.job_id) workspace.current?.scrollIntoView?.({ block: 'start' });
    }, [result?.job_id]);

    useEffect(() => {
        let active = true;
        supabase.auth.getSession().then(({data: {session}}) => {
            if (!session || !active) return;
            const pending = takeReview(session.user.id, '/ai-tailor');
            if (pending) {
                if (pending.comparisonTicket) {
                    setBaseline({ticket: pending.comparisonTicket, resume: pending.resume, job: pending.job});
                }
                setText(pending.resume);
                setJd(pending.job);
                setPages(pending.pages);
                setNotice('Inputs copied for review. Your saved resume is unchanged.');
            }
        });
        return () => { active = false; };
    }, []);

    useEffect(() => {
        if (!result) { setPreview(''); return; }
        const url = URL.createObjectURL(decode(result.pdf_base64, 'application/pdf'));
        setPreview(url);
        return () => URL.revokeObjectURL(url);
    }, [result]);

    function reset() {
        cover.reset();
        setResult(undefined);
        setComparison(undefined);
        setRetryJob('');
        setLatex('');
        setEdited(false);
        setError('');
    }

    async function run(label: string, task: (headers: { Authorization: string }) => Promise<void>) {
        setError('');
        setBusy(label);
        try {
            await task(await auth());
        } catch (err: any) {
            const detail = err.response?.data?.detail;
            const headers = err.response?.headers;
            if (err.response?.status === 429) {
                const until = retryTime(headers?.['retry-after']);
                const daily = headers?.['x-ratelimit-window'] === 'daily' || /daily limit/i.test(detail || '');
                const message = typeof detail === 'string' ? detail.replace(/ Retry in \d+ (seconds|minutes)\./, '')
                    : 'The request limit has been reached. Please wait before trying again.';
                setLimit({ until, message, daily });
                return;
            }
            const savedJob = headers?.['x-tailor-job-id'];
            if (!result && savedJob) setRetryJob(savedJob);
            if (retryJob && err.response?.status === 409 && /unavailable|expired|changed/i.test(detail)) {
                setRetryJob('');
            }
            setError(typeof detail === 'string' ? detail : err.code === 'ECONNABORTED'
                ? 'The request timed out. Check your history before submitting again.'
                : 'Could not complete your request. Check your connection or sign in again.');
        } finally {
            setBusy('');
        }
    }

    function upload(file: File) {
        if (file.size > 10 * 1024 * 1024) { setError('Choose a file up to 10 MB.'); return; }
        run('Reading your resume…', async headers => {
            const form = new FormData();
            form.append('file', file);
            const { data } = await axios.post(api + '/api/tailor/import', form, { headers, timeout: 35000 });
            reset();
            setSelected('');
            setText(typeof data.source === 'string' ? data.source : JSON.stringify(data.source, null, 2));
            setPages(data.page_count);
            setNotice((data.warnings || []).join(' '));
        });
    }

    const source = selected ? { resume_id: selected } : { resume_text: text };
    const payload = {
        ...source, job_description: jd, template_name: template, layout_mode: layout,
        original_pages: pages, processing_consent: true,
    };
    const replay = { ...payload, job_id: result?.job_id, profile_version: result?.profile_version, review_only: true };

    function generate(nextTemplate = template, nextLayout = layout) {
        if (result && (dirty || edited) && !window.confirm(edited && cover.letter
            ? 'Changing the layout will replace your resume edits and close the matching cover letter. Continue?'
            : 'This will replace your manual edits. Continue?')) return;
        if (limit && !result && !retryJob) return;
        run(retryJob ? 'Retrying saved PDF…' : result ? 'Applying layout…' : 'Tailoring your resume and preparing the PDF…', async headers => {
            const inputs = result ? replay : retryJob ? { ...payload, job_id: retryJob, review_only: true } : payload;
            const body = { ...inputs, template_name: nextTemplate, layout_mode: nextLayout };
            const { data } = await axios.post<Result>(api + '/api/ai/tailor', body, {
                headers: { ...headers, 'Idempotency-Key': crypto.randomUUID() }, timeout: 85000,
            });
            if (!data.pdf_base64 || !data.latex_code || !data.job_id) {
                setError('The service did not return a tailored PDF. Please try again later.');
                return;
            }
            setTemplate(nextTemplate);
            setLayout(nextLayout);
            setRetryJob('');
            setResult(data);
            if (edited) setComparison(undefined);
            setLatex(data.latex_code);
            if (edited) {
                cover.reset();
                setPreviewRevision(version => version + 1);
            }
            setEdited(false);
        });
    }

    function compile() {
        if (!result) return;
        if (cover.letter && !window.confirm('Updating your resume will close the current cover letter. Download or copy it first if you want to keep it. Continue?')) return;
        run('Compiling your edits…', async headers => {
            const { data } = await axios.post(api + '/api/ai/compile-only', { latex_code: latex }, { headers, timeout: 30000 });
            setResult({ ...result, pdf_base64: data.pdf_base64, latex_code: latex, warnings: [] });
            cover.reset();
            setEdited(true);
            setComparison(undefined);
            setPreviewRevision(version => version + 1);
        });
    }

    function compareMatch() {
        if (!result || !baseline || dirty) return;
        run('Comparing the same job requirements…', async headers => {
            let current = edited ? undefined : result.letter_source;
            if (!current) {
                const form = new FormData();
                form.append('file', decode(result.pdf_base64, 'application/pdf'), 'Tailored_Resume.pdf');
                const imported = await axios.post(api + '/api/tailor/import', form, {headers, timeout: 35000});
                if (!imported.data.source || imported.data.warnings?.length) {
                    setError('The preview could not be read reliably. Review the PDF before comparing.');
                    return;
                }
                current = typeof imported.data.source === 'string' ? imported.data.source : JSON.stringify(imported.data.source);
            }
            const response = await axios.post<Comparison>(api + '/api/ai/evaluate/compare',
                {ticket: baseline.ticket, resume_text: current}, {headers, timeout: 25000});
            setComparison(response.data);
        });
    }

    async function askApplicationQuestion(question: string, previous?: ApplicationDraft) {
        if (!result || dirty) throw new Error('Update the resume preview first.');
        setAsking(true);
        try {
            const { data } = await axios.post(api + '/api/ai/application-question', {
                tailored_latex: result.latex_code,
                job_description: jd,
                question,
                previous_question: previous?.originalQuestion,
                previous_answer: previous?.answer,
            }, { headers: await auth(), timeout: 45000 });
            if (typeof data.answer !== 'string' || !data.answer.trim()) {
                throw new Error('The answer was empty. Please try again.');
            }
            window.dispatchEvent(new CustomEvent('credit-balance', { detail: data.tokens_left }));
            return { answer: data.answer.trim() };
        } finally {
            setAsking(false);
        }
    }

    function docx() {
        run('Preparing Word document…', async headers => {
            const { data } = edited
                ? await axios.post(api + '/api/ai/compile-only', { latex_code: latex, export_docx: true }, { headers, timeout: 30000 })
                : await axios.post(api + '/api/ai/tailor', { ...replay, export_format: 'docx' }, { headers, timeout: 30000 });
            download(decode(data.docx_base64, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'), 'docx');
        });
    }

    const vacancy = [result?.job_context?.role, result?.job_context?.company].filter(Boolean).join(' · ');
    const savedName = saved.find(item => item.id === selected)?.resume_name;
    return <div className="page-container">
        <div ref={workspace} className={`tool-page-container tailor${result ? ' tailor-review' : ''}`}>
            <header className="tool-header">
                <h1 className="tool-header-title">Resume Tailor</h1>
                <p className="tool-header-subtitle">{result ? 'Review your resume before downloading.' : 'Match your experience to the role you want.'}</p>
            </header>
            <fieldset disabled={!!busy || asking || cover.loading}>
                <div className="tailor-controls glass-panel">
                    {result ? <button className="btn-outline tailor-back" onClick={() => {
                        if (!(edited || dirty || cover.dirty) || window.confirm('Return to inputs and discard your manual edits?')) reset();
                    }}><ArrowLeft size={17} /> Back to inputs</button> : <>
                        <div className="tailor-source">
                            <span>Resume file</span>
                            <label className="btn-outline tailor-upload"><Upload size={17} /> Upload resume
                                <input type="file" accept=".pdf,.docx,.txt,.json,.tex,.latex" onChange={e => {
                                    const file = e.target.files?.[0];
                                    e.target.value = '';
                                    if (file) upload(file);
                                }} />
                            </label>
                        </div>
                        {vaultStatus}
                        {saved.length > 0 && <label>Resume Vault
                            <select value={selected} onChange={e => { reset(); setSelected(e.target.value); setNotice(''); setPages(undefined); }}>
                                <option value="">Upload or paste</option>
                                {saved.map(item => <option key={item.id} value={item.id}>{item.resume_name}</option>)}
                            </select>
                        </label>}
                    </>}
                    <label>Template
                        <select value={template} onChange={e => result ? generate(e.target.value) : setTemplate(e.target.value)}>
                            {Object.entries(templates).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                        </select>
                    </label>
                    <label>Resume length
                        <select value={layout} onChange={e => result ? generate(template, e.target.value) : setLayout(e.target.value)}>
                            {Object.entries(lengths).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                        </select>
                    </label>
                </div>
                {!result && <>
                    <div className="tailor-columns">
                        <section className="tailor-panel glass-panel">
                            <div className="tailor-heading">
                                <h2><FileText size={20} /> Your resume</h2>
                                {!selected && <WordCount text={text} />}
                            </div>
                            {selected ? <div className="tailor-saved">
                                <FileCheck2 size={32} />
                                <strong>{savedName}</strong>
                                <span>Using your saved resume from the vault.</span>
                            </div> : <textarea aria-label="Resume text" value={text} placeholder="Paste your resume text here"
                                onChange={e => { reset(); setText(e.target.value); setNotice(''); setPages(undefined); }} />}
                            <small>{notice || (selected ? 'Choose “Upload or paste” to use a different file.' : 'PDF, DOCX, TXT, JSON or LaTeX · Up to 10 MB')}</small>
                        </section>
                        <section className="tailor-panel glass-panel">
                            <div className="tailor-heading">
                                <h2><BriefcaseBusiness size={20} /> Job description</h2>
                                <WordCount text={jd} />
                            </div>
                            <textarea aria-label="Job description" placeholder="Paste the job description here" value={jd}
                                onChange={e => { reset(); setJd(e.target.value); }} />
                            <small>Include the role, responsibilities and required skills.</small>
                        </section>
                    </div>
                    <div className="tailor-submit">
                        <button className="btn-premium" disabled={!(selected || text.trim()) || !jd.trim() || (!!limit && !retryJob)}
                            aria-describedby="tailor-generation-details"
                            onClick={() => generate()}>{retryJob ? <><RefreshCw size={18} /> Retry PDF for free</>
                                : <><Sparkles size={18} /> Tailor My Resume</>}</button>
                        <small id="tailor-generation-details">
                            {retryJob ? 'Uses your saved edits without another Gemini request. You can change the template first.' : <>
                            Tailoring sends your resume content and job description to Gemini.
                            Google may use free-tier inputs to improve its products.
                            A new tailored PDF costs 3 app credits.</>}
                        </small>
                    </div>
                </>}
                {busy && <p role="status"><LoaderCircle size={18} /> {busy}</p>}
                {limit && <p role="status">
                    {limit.message} {limit.daily && <>Resets at {new Date(limit.until).toLocaleString()} (local time). </>}
                    Try again in <span role="timer">{Math.floor(seconds / 3600)}:{String(Math.floor(seconds / 60) % 60).padStart(2, '0')}:{String(seconds % 60).padStart(2, '0')}</span>.
                </p>}
                {error && <p role="alert">{error}</p>}
                {result && <>
                    {!edited && result.mode === 'no_changes' &&
                        <p role="status">No changes were suggested. Your original wording is available to download. No credits charged.</p>}
                    {!edited && result.mode === 'ai' &&
                        <p role="status">{result.cached ? 'Saved result · ' : ''}AI-tailored resume · {result.accepted_edits || 0} bullet rewrites
                            {result.summary_accepted ? ' · Summary updated' : ''}{result.skill_edits ? ' · Skills updated' : ''} · {result.charged_credits} credits used.
                            Review facts and figures before downloading.</p>}
                    {result.warnings?.map(message => <p className="tailor-warning" key={message}>{message}</p>)}
                    {baseline && !selected && baseline.resume === text && baseline.job === jd &&
                        (comparison && !dirty ? <MatchChange comparison={comparison}/> :
                            <div className="match-change glass-panel">
                                <div><strong>Before and after tailoring</strong>
                                    <small>{dirty ? 'Regenerate the PDF to compare your latest edits.' :
                                        'Compare the same job requirements without another Gemini call.'}</small></div>
                                <button type="button" className="btn-outline" disabled={dirty} onClick={compareMatch}>
                                    Compare ATS match · Free
                                </button>
                            </div>)}
                    <div className="letter-submit">
                        <div>
                            <strong><Mail size={18}/>Matching cover letter</strong>
                            {vacancy && <small>{vacancy}</small>}
                            <small>{dirty ? 'Regenerate the resume PDF to use your latest edits.' : cover.letter
                                ? 'Your letter is available below the resume preview.'
                                : 'Gemini uses redacted facts from your original resume, your job description and the current draft for context.'}</small>
                        </div>
                        <a className="letter-link" href="#application-questions">Application questions ↓</a>
                        {cover.letter ? <a className="letter-btn letter-primary" href="#cover-letter-result">View cover letter ↓</a> :
                            <button type="button" className="letter-btn letter-primary" disabled={dirty || cover.loading}
                                onClick={() => cover.generate({...matchingSource(result, text, edited),
                                    job_description: jd, jobContext: result.job_context})}>
                                {cover.loading ? <><LoaderCircle size={17} className="letter-spinner"/>Preparing letter…</> :
                                    <><Sparkles size={17}/>Generate cover letter · 1 credit</>}
                            </button>}
                    </div>
                    {cover.error && <p className="letter-warning" role="alert">{cover.error}</p>}
                    <div className="tailor-columns tailor-output">
                        <section className="tailor-panel glass-panel" aria-labelledby="tailor-editor">
                            <h2 id="tailor-editor"><Code2 size={20} /> LaTeX editor</h2>
                            <div className="tailor-editor-actions">
                                <span className={dirty ? 'tailor-unsaved' : ''}>
                                    {dirty ? 'Preview needs updating' : 'Preview up to date'}
                                </span>
                                <button className="btn-outline" disabled={!dirty || !latex.trim()} onClick={compile}>
                                    <RefreshCw size={16} /> Regenerate PDF
                                </button>
                            </div>
                            <textarea spellCheck={false} aria-label="Edit LaTeX" value={latex} onChange={e => setLatex(e.target.value)} />
                        </section>
                        <section className="tailor-panel glass-panel" aria-labelledby="tailor-preview">
                            <h2 id="tailor-preview"><FileText size={20} /> Resume preview</h2>
                            <div className="tailor-downloads" role="group" aria-label="Download resume">
                                <button className="btn-premium" disabled={dirty} onClick={() => download(decode(result.pdf_base64, 'application/pdf'), 'pdf')}>
                                    <Download size={16} /> Download PDF
                                </button>
                                <button className="btn-outline" disabled={dirty} onClick={docx}>
                                    <Download size={16} /> Download DOCX
                                </button>
                                <button className="btn-outline" onClick={() => download(new Blob([latex]), 'tex')}>
                                    <Download size={16} /> Download LaTeX
                                </button>
                            </div>
                            {preview && <iframe title="Resume PDF" src={preview + '#toolbar=0&navpanes=0&view=FitH'} />}
                        </section>
                    </div>
                    {cover.letter && <LetterWorkspace key={cover.revision} letter={cover.letter} onDirty={cover.setDirty}
                        onBack={() => workspace.current?.scrollIntoView({block: 'start'})} backLabel="Back to resume"/>}
                    <ApplicationQuestions key={result.job_id + '-' + previewRevision} dirty={dirty}
                        asking={asking} onAsk={askApplicationQuestion} />
                </>}
            </fieldset>
        </div>
    </div>;
}
