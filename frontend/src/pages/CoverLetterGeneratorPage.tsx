import React, {useEffect, useRef, useState} from 'react';
import axios from 'axios';
import {useSearchParams} from 'react-router-dom';
import {ArrowDown, FileCheck2, FileText, LoaderCircle, Mail, Sparkles, Target} from 'lucide-react';
import PdfUploadButton from '../components/PdfUploadButton';
import {supabase} from '../supabaseClient';
import LetterWorkspace from './LetterWorkspace';
import {useCoverLetter} from './useCoverLetter';
import {useResumeVault} from './useResumeVault';
import {takeReview} from './reviewContext';
import './ToolPages.css';
import './LetterWorkspace.css';

const api = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

function jobDetails(job: string) {
    const role = job.match(/^\s*(?:job title|position|role|title)\s*[:-]\s*([^\n]{2,100})$/im)?.[1];
    const company = job.match(/^\s*(?:company|employer|organisation|organization)\s*[:-]\s*([^\n]{2,100})$/im)?.[1];
    const first = job.trim().split('\n')[0].trim();
    const pair = first.match(/^([^:|]{2,65})\s+(?:at|@|\|)\s+([^:|]{2,65})$/i);
    const title = /(?:engineer|analyst|intern|manager|developer|designer|specialist|associate|nurse|assistant|technician|officer|consultant|coordinator|director|accountant|lead)$/i;
    return {role: (role || (pair && title.test(pair[1]) ? pair[1] : title.test(first) && first.length < 65 ? first : '')).trim(),
        company: (company || (pair && title.test(pair[1]) ? pair[2] : '')).trim()};
}

export default function CoverLetterGeneratorPage() {
    const [params] = useSearchParams();
    const [mode, setMode] = useState('loading');
    const editor = mode === 'live' || (mode === 'preview' && params.get('preview') === '1');
    const [selectedId, setSelectedId] = useState<string>();
    const [resume, setResume] = useState('');
    const [job, setJob] = useState('');
    const [role, setRole] = useState<string>();
    const [company, setCompany] = useState<string>();
    const [recipient, setRecipient] = useState('');
    const [warnings, setWarnings] = useState<string[]>([]);
    const [confirmed, setConfirmed] = useState(false);
    const [dragging, setDragging] = useState(false);
    const [editingRevision, setEditingRevision] = useState(0);
    const inputs = useRef<HTMLDivElement>(null);
    const touched = useRef(false);
    const {resumes, status} = useResumeVault();
    const selected = selectedId === undefined ? resumes[0] : resumes.find(r => r.id === selectedId);
    const resumeText = selected?.resume_text ?? resume;
    const detected = jobDetails(job);
    const {letter, loading, error, setError, generate, revision, setDirty} = useCoverLetter();

    useEffect(() => {
        const controller = new AbortController();
        axios.get(api + '/api/ai/coverletter/capabilities', {timeout: 15000, signal: controller.signal})
            .then(r => setMode(r.data.editor))
            .catch(() => { if (!controller.signal.aborted) setMode('off'); });
        supabase.auth.getSession().then(({data: {session}}) => {
            if (!session || controller.signal.aborted || touched.current) return;
            const pending = takeReview(session.user.id, '/cover-letter');
            if (pending) {
                setSelectedId('');
                setResume(pending.resume);
                setJob(pending.job);
            }
        });
        return () => controller.abort();
    }, []);

    function updateResume(value: string, notes: string[] = []) {
        touched.current = true;
        setSelectedId('');
        setResume(value);
        setWarnings(notes);
        setConfirmed(false);
        setError('');
    }

    function drop(e: React.DragEvent) {
        e.preventDefault();
        setDragging(false);
        const file = e.dataTransfer.files[0];
        if (loading || !file) return;
        if (!/\.(txt|json)$/i.test(file.name) || file.size > 10 * 1024 * 1024) {
            setError('Drop a TXT or JSON file up to 10 MB here. Use Import resume for other formats.');
            return;
        }
        file.text().then(value => updateResume(value)).catch(() => setError('Could not read this file.'));
    }

    function submit(sample = false) {
        const details = editor ? {editor: true, role: (role ?? detected.role).trim(),
            company: (company ?? detected.company).trim(), recipient: recipient.trim()} : {};
        generate({
            resume_text: resumeText, job_description: job, ...details,
            source_revision: selected ? selected.id + '/' + (selected.tailor_source_version ?? '') : undefined
        }, sample);
    }

    function backToInputs() {
        setEditingRevision(revision);
        requestAnimationFrame(() => inputs.current?.scrollIntoView({block: 'start'}));
    }

    return <div className="page-container">
        <div className="tool-page-container letter-page">
            <div ref={inputs} hidden={revision !== editingRevision} className="letter-inputs">
                <header className="tool-header">
                    <h1 className="tool-header-title">Cover Letter Generator</h1>
                    <p className="tool-header-subtitle">Turn relevant experience into a personal letter for the role.</p>
                </header>
                <fieldset disabled={loading}>
                    <div className="letter-grid">
                        <section className="letter-card">
                            <div className="letter-heading">
                                <h2><FileText size={20}/>Your resume</h2>
                                <PdfUploadButton structured extended onTextExtracted={updateResume} disabled={loading}/>
                            </div>
                            {status}
                            {resumes.length > 0 && <label className="letter-field">Resume Vault
                                <select value={selected?.id || ''} onChange={e => {
                                    updateResume('');
                                    setSelectedId(e.target.value);
                                }}>
                                    <option value="">Upload or paste a resume</option>
                                    {resumes.map(r => <option key={r.id} value={r.id}>{r.resume_name}</option>)}
                                </select>
                            </label>}
                            {selected ? <div className="letter-saved">
                                <FileCheck2 size={34}/><strong>{selected.resume_name}</strong>
                                <small>Selected from your vault</small>
                                <button type="button" className="letter-btn" onClick={() => updateResume('')}>Paste another resume</button>
                            </div> : <textarea aria-label="Resume text" value={resume} className={dragging ? 'letter-drag' : ''}
                                onChange={e => updateResume(e.target.value, warnings)}
                                onDragOver={e => { e.preventDefault(); setDragging(true); }}
                                onDragLeave={() => setDragging(false)} onDrop={drop}
                                placeholder="Paste your resume, drop a TXT or JSON file, or import a document above."/>}
                            {warnings.length > 0 && <aside className="letter-warning">
                                {warnings.map(note => <p key={note}>{note}</p>)}
                                <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>
                                    I reviewed the extracted text and corrected any issues.</label>
                            </aside>}
                        </section>
                        <section className="letter-card">
                            <div className="letter-heading">
                                <h2><Target size={20}/>Job description</h2>
                                <small>{job.match(/\S+/g)?.length || 0} words</small>
                            </div>
                            <textarea aria-label="Job description" value={job} maxLength={40000} placeholder="Paste the job title, company, responsibilities and requirements."
                                onChange={e => {
                                    touched.current = true;
                                    setJob(e.target.value);
                                    setRole(undefined);
                                    setCompany(undefined);
                                    setRecipient('');
                                    setError('');
                                }}/>
                        </section>
                    </div>
                    {editor && <section className="letter-card letter-settings">
                        <div className="letter-heading">
                            <h2>Application details</h2>
                            <button type="button" className="letter-btn" onClick={() => submit(true)}>Try a fictional sample · Free</button>
                        </div>
                        <div className="letter-fields">
                            <label className="letter-field">Role<input value={role ?? detected.role} maxLength={110}
                                placeholder="From job description" onChange={e => setRole(e.target.value)}/></label>
                            <label className="letter-field">Company<input value={company ?? detected.company} maxLength={110}
                                placeholder="Optional" onChange={e => setCompany(e.target.value)}/></label>
                            <label className="letter-field">Recipient<input value={recipient} maxLength={90}
                                placeholder="Hiring Manager" onChange={e => setRecipient(e.target.value)}/></label>
                        </div>
                    </section>}
                    <div className="letter-submit">
                        <div><strong>Personalized for this role</strong>
                            <small>Gemini receives redacted examples and job details. Reopen the same letter within one hour for free.</small>
                        </div>
                        <button type="button" className="letter-btn letter-primary" onClick={() => submit()}
                            disabled={mode === 'loading' || loading || (!!warnings.length && !confirmed) || !resumeText.trim() || !job.trim()}>
                            {loading ? <><LoaderCircle size={18} className="letter-spinner"/>Preparing letter…</> :
                                <><Sparkles size={18}/>Generate cover letter · 1 credit</>}
                        </button>
                    </div>
                </fieldset>
                {loading && <p className="letter-progress" role="status"><Mail size={18}/>Preparing your draft and download files…</p>}
                {error && <p role="alert" className="letter-warning">{error}</p>}
                {letter && <a className="letter-link" href="#cover-letter-result">Return to last draft <ArrowDown size={15}/></a>}
            </div>
            {letter && <LetterWorkspace key={revision} letter={letter} onDirty={setDirty}
                onBack={backToInputs} backLabel="Edit inputs"/>}
        </div>
    </div>;
}
