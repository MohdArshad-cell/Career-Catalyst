import React, {useEffect, useMemo, useState} from 'react';
import axios from 'axios';
import {Check, Copy, Download, RefreshCw, Undo2} from 'lucide-react';
import {supabase} from '../supabaseClient';
import {retryWhen} from './reviewContext';
import './LetterWorkspace.css';

const api = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

interface Files {
    pdf_base64?: string;
    docx_base64?: string;
    latex_code?: string;
    export_error?: string;
    docx_error?: string;
}

export interface Letter extends Files {
    header: {name: string; contacts: {label: string; url: string}[]; date: string};
    evidence: {id: string; context: string; text: string}[];
    focus: string;
    text: string;
    status: string;
    mode?: 'verified' | 'assisted' | 'needs_review' | 'partial' | 'local' | 'sample';
    complete?: boolean;
    ticket: string;
    note: string;
    retry_at?: number;
    cached: boolean;
    charged_credits: number;
}

function decode(content: string, type: string) {
    return new Blob([Uint8Array.from(atob(content), c => c.charCodeAt(0))], {type});
}

function save(blob: Blob, extension: string) {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'Cover_Letter.' + extension;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function WordDownload({file}: {file: string}) {
    return <button type="button" className="btn-outline" style={{width: 'auto'}}
        onClick={() => save(decode(file, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'), 'docx')}>
        <Download size={15}/> DOCX
    </button>;
}

function lines(text: string) {
    return text.split(/\r?\n/).map(s => s.trim().replace(/\s+/g, ' ')).filter(Boolean);
}

export function LetterSummary({letter}: {letter: Letter}) {
    const sample = letter.status === 'sample';
    const review = letter.mode === 'needs_review' || letter.mode === 'partial';
    const note = letter.note || (letter.mode === 'verified' ? 'Written by AI and checked against your resume.' : '');
    return <>
        <div className="letter-summary">
            <h2>{sample ? 'Sample Cover Letter' : 'Your Cover Letter'}</h2>
            <span>{letter.cached && 'Reopened · '}{letter.charged_credits ? '1 credit used' : 'No credits charged'}</span>
        </div>
        {note && <p className={review ? 'letter-warning' : undefined}>{note}{retryWhen(letter.retry_at)}</p>}
    </>;
}

export default function LetterWorkspace({letter, onDirty}: {letter: Letter; onDirty: (dirty: boolean) => void}) {
    const [text, setText] = useState(letter.text);
    const [verified, setVerified] = useState(letter.text);
    const [files, setFiles] = useState<Files>(letter);
    const [pdf, setPdf] = useState('');
    const [error, setError] = useState(letter.export_error || letter.docx_error || '');
    const [word, setWord] = useState({text: letter.text, file: letter.docx_base64});
    const [busy, setBusy] = useState(false);
    const [reviewed, setReviewed] = useState(false);
    const [copied, setCopied] = useState(false);
    const {header} = letter;
    const dirty = text !== verified;
    const modified = text !== letter.text;
    const ready = !dirty && !!files.pdf_base64;
    const docx = word.text === text ? word.file : !dirty ? files.docx_base64 : undefined;
    const changed = useMemo(() => lines(text).filter(line => !lines(letter.text).includes(line)), [text, letter.text]);
    useEffect(() => {
        onDirty(dirty);
        if (!dirty) return;
        const confirmExit = (e: BeforeUnloadEvent) => {e.preventDefault(); e.returnValue = '';};
        window.addEventListener('beforeunload', confirmExit);
        return () => window.removeEventListener('beforeunload', confirmExit);
    }, [dirty, onDirty]);
    useEffect(() => {
        if (!files.pdf_base64) return;
        const url = URL.createObjectURL(decode(files.pdf_base64, 'application/pdf'));
        setPdf(url);
        return () => URL.revokeObjectURL(url);
    }, [files]);

    function edit(value: string) {
        setText(value);
        setError('');
        setCopied(false);
        setReviewed(false);
    }

    async function copy() {
        const contacts = header.contacts.map(c => c.url && !c.url.startsWith('mailto:')
            ? c.label + ' (' + c.url + ')' : c.label);
        const content = [header.name, contacts.join(' | '), header.date, ...lines(text)].filter(Boolean).join('\n\n');
        try {
            await navigator.clipboard.writeText(content);
            setCopied(true);
        } catch {
            setError('Clipboard permission unavailable. Select the text in the editor to copy it.');
        }
    }

    async function render() {
        if (busy || (dirty && !reviewed)) return;
        setBusy(true);
        setError('');
        try {
            const {data: {session}} = await supabase.auth.getSession();
            if (!session) { setError('Sign in again before exporting.'); return; }
            const {data} = await axios.post(api + '/api/ai/coverletter/export',
                {ticket: letter.ticket, text, reviewed: true}, {
                    headers: {Authorization: 'Bearer ' + session.access_token}, timeout: 55000
                });
            const result = data.cover_letter;
            setWord({text, file: result.docx_base64});
            if (!result.pdf_base64) {
                setError(result.export_error || 'The PDF could not be verified. Your edits are still here.');
                return;
            }
            setFiles(result);
            setError(result.docx_error || '');
            setVerified(text);
            setReviewed(false);
        } catch (err) {
            const detail = axios.isAxiosError(err) && err.response?.data?.detail;
            setError(typeof detail === 'string' ? detail : 'Could not update the export. Your edits are still here.');
        } finally {
            setBusy(false);
        }
    }

    return <section className="letter-work">
        <LetterSummary letter={letter}/>
        <div className="letter-grid">
            <section className="panel glass-panel">
                <div className="letter-summary"><h3>Letter text</h3>
                    <small>{text.trim().split(/\s+/).filter(Boolean).length} words</small>
                </div>
                <p>Edits stay on this page. Header and date are added automatically.</p>
                <textarea value={text} maxLength={6000} disabled={busy} aria-label="Edit cover letter"
                    onChange={e => edit(e.target.value)} spellCheck/>
                {modified && <small>User-edited text · Only the layout and exported text are checked.</small>}
                {dirty && <div className="letter-warning">
                    <strong>Review your edits</strong>
                    {changed.length > 0 && <details>
                        <summary>Check new wording against your evidence</summary>
                        {changed.map((line, i) => <p key={i}>{line}</p>)}
                    </details>}
                    <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)}/>
                        I checked all new claims, names and numbers for accuracy.</label>
                </div>}
                <div className="letter-tools">
                    {dirty && <button type="button" disabled={busy} onClick={() => edit(verified)}><Undo2 size={15}/> Restore last version</button>}
                    {modified && verified !== letter.text && <button type="button" disabled={busy} onClick={() => edit(letter.text)}>Original draft</button>}
                </div>
                <details className="letter-evidence">
                    <summary>Sources for the original draft</summary>
                    {letter.focus && <p>Job description · {letter.focus}</p>}
                    {letter.evidence.map(r => <div key={r.id}><strong>{r.context}</strong><p>{r.text}</p></div>)}
                    {!letter.evidence.length && <p>No verified examples. Add a specific project or work example.</p>}
                </details>
            </section>
            <section className="panel glass-panel">
                <div className="letter-tools">
                    <button disabled={!text.trim()} onClick={copy}>{copied ? <Check size={15}/> : <Copy size={15}/>}{copied ? 'Copied' : 'Copy'}</button>
                    <button disabled={!ready} onClick={() => save(decode(files.pdf_base64!, 'application/pdf'), 'pdf')}><Download size={15}/>PDF</button>
                    <button disabled={!ready || !files.latex_code} onClick={() => save(new Blob([files.latex_code!], {type: 'text/plain;charset=utf-8'}), 'tex')}>LaTeX</button>
                    {docx && <WordDownload file={docx}/>}
                </div>
                {!ready && <div className="letter-refresh">
                    <span>{pdf ? 'Previous PDF is out of date.' : 'Live text preview'}</span>
                    <button className="btn-premium" disabled={busy || (dirty && !reviewed) || text.trim().length < 10} onClick={render}>
                        <RefreshCw size={15}/>{busy ? 'Rendering…' : dirty ? 'Update PDF · Free' : 'Retry PDF · Free'}
                    </button>
                </div>}
                {error && <p className="letter-warning" role="alert">{error}</p>}
                {ready && pdf ? <iframe title="Verified cover letter" src={pdf + '#toolbar=0&view=FitH'}/> :
                    <article className="letter-paper">
                        <h3>{header.name}</h3>
                        <div>{header.contacts.map(c => c.url ?
                            <a key={c.url} href={c.url} target="_blank" rel="noreferrer">{c.label}</a> : <span key={c.label}>{c.label}</span>)}</div>
                        <hr/><p>{header.date}</p>
                        {lines(text).map((s, i) => <p key={i}>{s}</p>)}
                    </article>}
                {!ready && pdf && <details><summary>Previous PDF · Out of date</summary>
                    <iframe title="Previous cover letter" src={pdf + '#toolbar=0'}/></details>}
            </section>
        </div>
    </section>;
}
