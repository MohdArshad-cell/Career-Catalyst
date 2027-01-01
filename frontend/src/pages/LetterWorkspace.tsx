import React, {useEffect, useRef, useState} from 'react';
import axios from 'axios';
import {ArrowUp, Check, Code2, Copy, Download, Eye, FileText, PenLine, RefreshCw, Undo2} from 'lucide-react';
import {supabase} from '../supabaseClient';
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
    mode?: 'ai' | 'sample';
    ticket?: string;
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

function lines(text: string) {
    return text.split(/\r?\n/).map(s => s.trim().replace(/\s+/g, ' ')).filter(Boolean);
}

interface Props {
    letter: Letter;
    onDirty: (dirty: boolean) => void;
    onBack: () => void;
    backLabel: string;
}

export default function LetterWorkspace({letter, onDirty, onBack, backLabel}: Props) {
    const workspace = useRef<HTMLElement>(null);
    const [text, setText] = useState(letter.text);
    const [verified, setVerified] = useState(letter.text);
    const [files, setFiles] = useState<Files>(letter);
    const [pdf, setPdf] = useState('');
    const [source, setSource] = useState(false);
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
    const originalLines = new Set(lines(letter.text));
    const changed = lines(text).filter(line => !originalLines.has(line));
    const refresh = !!letter.ticket && (!ready || !docx);

    useEffect(() => {
        workspace.current?.focus({preventScroll: true});
        workspace.current?.scrollIntoView({block: 'start'});
    }, []);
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
    }, [files.pdf_base64]);

    function edit(value: string) {
        setText(value);
        setSource(false);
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
        if (busy || !letter.ticket || (dirty && !reviewed)) return;
        setBusy(true);
        setError('');
        try {
            const {data: {session}} = await supabase.auth.getSession();
            if (!session) { setError('Sign in again before exporting.'); return; }
            const {data} = await axios.post(api + '/api/ai/coverletter/export',
                {ticket: letter.ticket, text, reviewed: true}, {
                    headers: {Authorization: 'Bearer ' + session.access_token}, timeout: 55000
                });
            const result: Files = data.cover_letter;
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

    return <section className="letter-work" id="cover-letter-result" aria-label="Cover letter" tabIndex={-1} ref={workspace}>
        <header className="letter-top">
            <div>
                <span className="letter-kicker">{letter.mode === 'sample' ? 'Sample letter' : 'Cover letter'}</span>
                <h2>{letter.focus || header.name}</h2>
                <small>{letter.cached && 'Reopened · '}{letter.charged_credits ? '1 credit used' : 'No credits charged'}
                    {letter.ticket && ' · Free export updates for one hour'}</small>
            </div>
            <button type="button" className="letter-btn" onClick={onBack} disabled={busy}><ArrowUp size={16}/>{backLabel}</button>
        </header>
        <div className="letter-grid">
            <section className="letter-card">
                <div className="letter-heading">
                    <h3><PenLine size={18}/>{letter.ticket ? 'Letter editor' : 'Letter text'}</h3>
                    <small>{text.trim().split(/\s+/).filter(Boolean).length} words</small>
                </div>
                <div className="letter-tools">
                    <div className="letter-switch">
                        <button type="button" aria-pressed={!source} onClick={() => setSource(false)}><FileText size={15}/>Text</button>
                        <button type="button" aria-pressed={source} disabled={!ready || !files.latex_code}
                            onClick={() => setSource(true)}><Code2 size={15}/>LaTeX</button>
                    </div>
                    <button type="button" className="letter-btn" disabled={!text.trim()} onClick={copy}>
                        {copied ? <Check size={15}/> : <Copy size={15}/>}{copied ? 'Copied' : 'Copy letter'}
                    </button>
                </div>
                {source ? <textarea key="source" className="letter-code" aria-label="LaTeX source" value={files.latex_code} readOnly spellCheck={false}/> :
                    <textarea key="text" value={text} maxLength={6000} readOnly={!letter.ticket} disabled={busy}
                        aria-label={letter.ticket ? 'Edit cover letter' : 'Cover letter text'} onChange={e => edit(e.target.value)} spellCheck/>}
                <small>{source ? 'The source reflects the current PDF. Edit the Text tab to make changes.' :
                    'Review names, numbers and claims before sending. Your contact header and date are added automatically.'}</small>
                {(dirty || modified) && <div className="letter-tools">
                    {dirty && <button type="button" className="letter-btn" disabled={busy} onClick={() => edit(verified)}><Undo2 size={15}/>Undo edits</button>}
                    {modified && verified !== letter.text && <button type="button" className="letter-btn" disabled={busy} onClick={() => edit(letter.text)}>Original draft</button>}
                </div>}
                <details className="letter-evidence">
                    <summary>Resume details used for this draft</summary>
                    {letter.evidence?.map(r => <div key={r.id}><strong>{r.context}</strong><p>{r.text}</p></div>)}
                    {!letter.evidence?.length && <p>No resume details available.</p>}
                </details>
            </section>
            <section className="letter-card">
                <div className="letter-heading">
                    <h3><Eye size={19}/>{ready ? 'PDF preview' : 'Text preview'}</h3>
                    <span className={'letter-state' + (ready && docx ? ' complete' : '')}>
                        {dirty ? 'Edits pending' : ready && docx ? 'Ready to download' : 'Check exports'}
                    </span>
                </div>
                <div className="letter-downloads" role="group" aria-label="Download cover letter">
                    <button type="button" className="letter-btn letter-primary" disabled={!ready}
                        onClick={() => save(decode(files.pdf_base64!, 'application/pdf'), 'pdf')}><Download size={16}/>Download PDF</button>
                    <button type="button" className="letter-btn" disabled={!docx}
                        onClick={() => save(decode(docx!, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'), 'docx')}>
                        <Download size={15}/>DOCX</button>
                    <button type="button" className="letter-btn" disabled={!ready || !files.latex_code}
                        onClick={() => save(new Blob([files.latex_code!], {type: 'text/plain;charset=utf-8'}), 'tex')}>
                        <Download size={15}/>LaTeX</button>
                </div>
                {refresh && <div className="letter-refresh">
                    {dirty && <>
                        {changed.length > 0 && <details>
                            <summary>Review changed paragraphs</summary>
                            {changed.map((line, i) => <p key={i}>{line}</p>)}
                        </details>}
                        <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)}/>
                            I checked my edits for accuracy.</label>
                    </>}
                    <button type="button" className="letter-btn letter-primary" disabled={busy || (dirty && !reviewed) || text.trim().length < 10} onClick={render}>
                        <RefreshCw size={15}/>{busy ? 'Updating…' : dirty ? 'Update files · Free' : 'Retry export · Free'}
                    </button>
                </div>}
                {error && <p className="letter-warning" role="alert">{error}</p>}
                {ready && pdf ? <iframe title="Cover letter PDF" src={pdf + '#toolbar=0&navpanes=0&view=FitH'}/> :
                    <article className="letter-paper">
                        <h3>{header.name}</h3>
                        <div>{header.contacts.map((c, i) => c.url ?
                            <a key={i} href={c.url} target="_blank" rel="noreferrer">{c.label}</a> : <span key={i}>{c.label}</span>)}</div>
                        <hr/><p>{header.date}</p>
                        {lines(text).map((s, i) => <p key={i}>{s}</p>)}
                    </article>}
                {!ready && pdf && <details><summary>Previous PDF · Out of date</summary>
                    <iframe title="Previous cover letter" src={pdf + '#toolbar=0'}/></details>}
            </section>
        </div>
    </section>;
}
