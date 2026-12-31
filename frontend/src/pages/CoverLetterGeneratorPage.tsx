import React, { useState } from 'react';
import axios from 'axios';
import { useNavigate, useSearchParams } from 'react-router-dom';
import LetterWorkspace, {Letter, WordDownload} from './LetterWorkspace';
import {retryWhen, takeReview} from './reviewContext';



import PdfUploadButton from '../components/PdfUploadButton';
import AiLoadingState from '../components/AiLoadingState';
import { useToast } from '../components/Toast';
import { supabase } from '../supabaseClient';
import { Mail, FileText, Target } from 'lucide-react';
import './ToolPages.css';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

function jobDetails(job: string) {
    const role = job.match(/^\s*(?:job title|position|role|title)\s*[:-]\s*([^\n]{2,100})$/im)?.[1];
    const company = job.match(/^\s*(?:company|employer|organisation|organization)\s*[:-]\s*([^\n]{2,100})$/im)?.[1];
    const first = job.trim().split('\n')[0].trim();
    const pair = first.match(/^([^:|]{2,65})\s+(?:at|@|\|)\s+([^:|]{2,65})$/i);
    const title = /(?:engineer|analyst|intern|manager|developer|designer|specialist|associate|nurse|assistant|technician|officer|consultant|coordinator|director|accountant|lead)$/i;
    return {role: (role || (pair && title.test(pair[1]) ? pair[1] : title.test(first) && first.length < 65 ? first : '')).trim(),
        company: (company || (pair && title.test(pair[1]) ? pair[2] : '')).trim()};
}

const loadingSteps = [
    "⏳ Reviewing job responsibilities...",
    "🧠 Extracting Top Matching Achievements from Resume...",
    "✍️ Preparing your letter and PDF..."
];

const CoverLetterGeneratorPage: React.FC = () => {
    const navigate = useNavigate();
    const { showToast } = useToast();

    const [resumeText, setResumeText] = useState('');
    const [jobDescription, setJobDescription] = useState('');
    const [latexCode, setLatexCode] = useState<string>('');
    const [pdfData, setPdfData] = useState<string | null>(null);
    
    const [isLoading, setIsLoading] = useState(false);
    const [loadingStep, setLoadingStep] = useState(0);
    const [error, setError] = useState('');
    const [warnings, setWarnings] = useState<string[]>([]);
    const [confirmed, setConfirmed] = useState(false);
    const [isDragging, setIsDragging] = useState(false);
    const [savedResumes, setSavedResumes] = useState<any[]>([]);
    const [selectedResumeId, setSelectedResumeId] = useState<string>('');
    const edited = React.useRef(false);
    const [params] = useSearchParams();
    const [mode, setMode] = useState('loading');
    const preview = mode === 'live' || (mode === 'preview' && params.get('preview') === '1');
    const [letter, setLetter] = useState<Letter>();
    const [result, setResult] = useState<Letter>();
    const [dirty, setDirty] = useState(false);
    const workspace = React.useRef<HTMLDivElement>(null);
    const [role, setRole] = useState<string>();
    const [company, setCompany] = useState<string>();
    const [recipient, setRecipient] = useState('');
    const detected = jobDetails(jobDescription);
    const options = {role: (role ?? detected.role).trim(), company: (company ?? detected.company).trim(),
        recipient: recipient.trim()};
    React.useEffect(() => {
        axios.get(API_BASE_URL + '/api/ai/coverletter/capabilities', {timeout: 15000})
            .then(r => setMode(r.data.editor)).catch(() => setMode('off'));
    }, []);
    React.useEffect(() => {
        if (letter) workspace.current?.scrollIntoView({behavior: 'smooth', block: 'start'});
    }, [letter]);

    const updateResume = (text: string, notes: string[] = []) => {
        edited.current = true;
        setSelectedResumeId('');
        setResumeText(text);
        setWarnings(notes);
        setConfirmed(false);
        setError('');
    };

    // --- AUTO-LOAD MASTER RESUMES ---
    React.useEffect(() => {
        let active = true;
        const fetchMasterResumes = async () => {
            try {
                const { data: { session } } = await supabase.auth.getSession();
                if (!active || !session) return;
                const pending = takeReview(session.user.id, '/cover-letter');
                if (pending && !edited.current) {
                    edited.current = true;
                    setResumeText(pending.resume);
                    setJobDescription(pending.job);
                }
                const res = await axios.get(`${API_BASE_URL}/api/profile/resume`, {
                    headers: { Authorization: `Bearer ${session.access_token}` }
                });
                if (active && res.data.resumes && res.data.resumes.length > 0) {
                    setSavedResumes(res.data.resumes);
                    if (edited.current) return;
                    // Select the first one by default
                    setSelectedResumeId(res.data.resumes[0].id);
                    setResumeText(res.data.resumes[0].resume_text);
                }
            } catch (err) {
                setError('Vault unavailable. You can paste your resume.');
            }
        };
        fetchMasterResumes();
        return () => { active = false; };
    }, []);

    const handleResumeSelection = (e: React.ChangeEvent<HTMLSelectElement>) => {
        const id = e.target.value;
        setWarnings([]);
        setConfirmed(false);
        setSelectedResumeId(id);
        if (id) {
            const selected = savedResumes.find(r => r.id === id);
            if (selected) setResumeText(selected.resume_text);
        } else {
            setResumeText(''); // 'custom' option selected
        }
    };

    // --- DRAG & DROP LOGIC ---
    const handleDragOver = (e: React.DragEvent) => {
        e.preventDefault();
        setIsDragging(true);
    };

    const handleDragLeave = () => {
        setIsDragging(false);
    };

    const handleDrop = (e: React.DragEvent) => {
        e.preventDefault();
        setIsDragging(false);
        const file = e.dataTransfer.files[0];
        if (file && (file.type === "application/json" || file.type === "text/plain")) {
            const reader = new FileReader();
            reader.onload = (event) => {
                if (event.target?.result) updateResume(event.target.result as string);
            };
            reader.readAsText(file);
        } else if (file && file.type === "application/pdf") {
            showToast('For PDF files, please use the "Upload PDF" button above.', 'info');
        } else {
            showToast('Please drop a valid .txt or .json file, or use the Upload PDF button.', 'warning');
        }
    };

    // --- MAIN API CALL (WITH TOLL PLAZA 🚧) ---
    const handleGenerateCoverLetter = async (sample = false) => {
        if (isLoading || (dirty && !window.confirm('Replace your unsaved edits if a new draft is returned?'))) return;
        if (!sample && (!resumeText.trim() || !jobDescription.trim())) {
            setError('Please provide both your resume and the job description.');
            return;
        }
        
        setIsLoading(true);
        setError('');
        setLatexCode('');
        setResult(undefined);
        setPdfData(null);
        setLoadingStep(0);

        let stepInterval: any = null; // Initialize safely so it can be cleared on error

        try {
            // 🛑 TOLL PLAZA CHECK 1: Ensure User is Logged In
            const { data: { session } } = await supabase.auth.getSession();
            const user = session?.user;

            if (!user || !session) {
                showToast('You must be logged in to use this AI tool.', 'warning');
                setIsLoading(false);
                setTimeout(() => navigate('/login'), 2000);
                return;
            }

            // ✅ Start Loading Animation
            stepInterval = setInterval(() => {
                setLoadingStep(prev => prev < 2 ? prev + 1 : prev);
            }, 3000);

            const selected = savedResumes.find(r => r.id === selectedResumeId);
            const payload = { resume_text: resumeText, job_description: jobDescription,
                source_revision: selected ? selected.id + '/' + (selected.tailor_source_version ?? '') : undefined };
            
            // ✅ API CALL WITH HEADERS: Sending the session token to the FastAPI Gatekeeper
            const response = await axios.post(API_BASE_URL + '/api/ai/coverletter' + (sample ? '/sample' : ''),
                sample ? {} : preview ? {...payload, editor: true, ...options} : payload, {
                timeout: 85000,
                headers: {
                    'Authorization': `Bearer ${session.access_token}`,
                    'Idempotency-Key': crypto.randomUUID(),
                    'Content-Type': 'application/json'
                }
            });
            
            if (stepInterval) clearInterval(stepInterval); 
            
            const draft: Letter = response.data.cover_letter;
            if (draft?.ticket && (preview || !draft.pdf_base64)) {
                setLetter(draft);
                setDirty(false);
            } else if (draft?.pdf_base64 || draft?.text) {
                setLetter(undefined);
                setDirty(false);
                setResult(draft);
                setLatexCode(draft.latex_code || '');
                setPdfData(draft.pdf_base64 || null);
            } else {
                throw new Error("Invalid response format received from server.");
            }
        } catch (err: any) {
            if (stepInterval) clearInterval(stepInterval); // Prevent infinite loading loop on failure

            if (err.response?.status === 401 || err.response?.status === 403) {
                setError('Sign in again to continue.');
                return;
            }

            if (err.response?.status === 429) {
                const delay = Number(err.response.headers?.['retry-after']);
                setError('Requests are temporarily limited.' + retryWhen(delay ? Date.now()/1000 + delay : undefined));
                setIsLoading(false);
                return;
            }

            const detail = err.response?.data?.detail;
            setError(typeof detail === 'string' ? detail : 'Could not retrieve your letter. Check your inputs and try again.');
        } finally {
            setIsLoading(false);
        }
    };

    // --- DOWNLOAD HANDLERS ---
    const handleDownloadPdf = () => {
        if (!pdfData) return;
        const byteCharacters = atob(pdfData);
        const byteNumbers = new Array(byteCharacters.length);
        for (let i = 0; i < byteCharacters.length; i++) byteNumbers[i] = byteCharacters.charCodeAt(i);
        const blob = new Blob([new Uint8Array(byteNumbers)], { type: 'application/pdf' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'Tailored_Cover_Letter.pdf';
        link.click();
    };

    const handleDownloadLatex = () => {
        if (!latexCode) return;
        const blob = new Blob([latexCode], { type: 'text/plain' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'Cover_Letter.tex';
        link.click();
    };

    return (
        <div className="page-container">
            
            
            

            <div className="tool-page-container">
                
                <div className="tool-header">
                    <div className="badge-neutral">
                        <Mail size={16} /> Pitch Perfect
                    </div>
                    <h1 className="tool-header-title">{preview ? 'Cover Letter Studio · Preview' : 'AI Cover Letter Generator'}</h1>
                    <p className="tool-header-subtitle">Connect your experience to the role. Contact details are added locally.</p>
                </div>

                <div className="tool-input-grid">
                    <div className="panel glass-panel relative-panel">
                        <div className="panel-header">
                            <h2 className="panel-title">
                                <FileText size={22} color="#67e8f9" /> Your Resume
                            </h2>
                            {!selectedResumeId && (
                                <PdfUploadButton structured onTextExtracted={updateResume} disabled={isLoading} />
                            )}
                        </div>
                        
                        {savedResumes.length > 0 && (
                            <div style={{ marginBottom: '1rem' }}>
                                <label style={{ display: 'block', marginBottom: '0.5rem', color: '#94a3b8', fontSize: '0.9rem' }}>Select from Vault:</label>
                                <select 
                                    className="premium-select"
                                    value={selectedResumeId}
                                    onChange={handleResumeSelection}
                                    disabled={isLoading}
                                    style={{ width: '100%', padding: '0.8rem', backgroundColor: 'rgba(15, 23, 42, 0.6)', color: 'white', border: '1px solid rgba(255,255,255,0.1)', borderRadius: '8px' }}
                                >
                                    {savedResumes.map(r => (
                                        <option key={r.id} value={r.id}>{r.resume_name}</option>
                                    ))}
                                    <option value="">-- Upload / Paste Custom Resume --</option>
                                </select>
                            </div>
                        )}

                        {selectedResumeId ? (
                            <div style={{ padding: '2rem', textAlign: 'center', backgroundColor: 'rgba(16, 185, 129, 0.1)', border: '1px solid #10b981', borderRadius: '12px', flexGrow: 1, display: 'flex', flexDirection: 'column', justifyContent: 'center', marginTop: '1rem' }}>
                                <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>✅</div>
                                <h3 style={{ color: '#10b981', margin: '0 0 10px 0' }}>Using Saved Resume</h3>
                                <p style={{ color: '#94a3b8', fontSize: '0.9rem', margin: 0 }}>The letter uses relevant details from your selected resume.</p>
                            </div>
                        ) : (
                            <textarea
                                className={`premium-textarea drop-zone ${isDragging ? 'drag-active' : ''}`}
                                value={resumeText}
                                onChange={(e) => updateResume(e.target.value, warnings)}
                                onDragOver={handleDragOver}
                                onDragLeave={handleDragLeave}
                                onDrop={handleDrop}
                                placeholder='Paste your resume text, or choose "Import resume" above...'
                                disabled={isLoading}
                                style={{ flexGrow: 1 }}
                            />
                        )}
                    </div>
                    <div className="panel glass-panel">
                        <div className="panel-header">
                            <h2 className="panel-title">
                                <Target size={22} color="#67e8f9" /> Target Job Description
                            </h2>
                        </div>
                        <textarea
                            className="premium-textarea"
                            value={jobDescription}
                            onChange={(e) => {
                                setJobDescription(e.target.value);
                                setRole(undefined);
                                setCompany(undefined);
                                setRecipient('');
                            }}
                            placeholder="Paste the target JD here..."
                            disabled={isLoading}
                        />
                    </div>
                </div>

                {preview && <section className="letter-settings">
                    <div className="letter-summary"><h3>Application details</h3>
                        <button className="btn-outline" disabled={isLoading} onClick={() => handleGenerateCoverLetter(true)}>Try a sample · Free</button>
                    </div>
                    <p>{[options.role, options.company].filter(Boolean).join(' · ') || 'No clear title or employer found.'}
                        {' '}Leave unknown fields blank. The sample uses fictional details and no Gemini calls.</p>
                    <details>
                        <summary>Correct details or add a recipient</summary>
                        <div className="letter-fields">
                            <label>Role<input value={role ?? detected.role} disabled={isLoading} maxLength={110}
                                onChange={e => setRole(e.target.value)}/></label>
                            <label>Company<input value={company ?? detected.company} disabled={isLoading} maxLength={110}
                                onChange={e => setCompany(e.target.value)}/></label>
                            <label>Recipient<input value={recipient} placeholder="Hiring Manager" disabled={isLoading} maxLength={90}
                                onChange={e => setRecipient(e.target.value)}/></label>
                        </div>
                    </details>
                </section>}
                {warnings.length > 0 && <aside className="panel glass-panel">
                    {warnings.map(note => <p key={note}>{note}</p>)}
                    <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>
                        I reviewed the extracted text and corrected any issues.</label>
                </aside>}
                <div className="action-row text-center" style={{ margin: '3rem 0' }}>
                    <p>Gemini receives redacted resume evidence and job details. Reopen the same dated letter within one hour for free.</p>
                    {preview && <p>Keep this page open while editing. Export updates are free for one hour.</p>}
                    <button 
                        className="btn-premium pulse-glow massive-btn" 
                        onClick={() => handleGenerateCoverLetter()}
                        disabled={mode === 'loading' || isLoading || (!!warnings.length && !confirmed) || !resumeText.trim() || !jobDescription.trim()}
                        style={{ padding: '1.2rem 3rem', fontSize: '1.2rem', borderRadius: '50px', background: 'linear-gradient(135deg, #8b5cf6, #3b82f6)' }}
                    >
                        {isLoading ? 'Drafting Letter...' : 'Generate letter · 1 credit'}
                    </button>
                    {error && <div className="error-status" style={{ marginTop: '1rem', fontSize: '1.1rem' }}>{error}</div>}
                </div>

                {result && <section className="panel glass-panel" aria-live="polite">
                    <h3>{result.mode === 'local' ? 'Local draft' : result.mode === 'partial' ? 'Partially recovered draft' :
                        result.mode === 'verified' ? 'Verified AI letter' : 'Your cover letter'}</h3>
                    <p>{result.cached && 'Reopened · '}{result.charged_credits ? '1 credit used' : 'No credits charged'}</p>
                    {result.note && <p>{result.note}{retryWhen(result.retry_at)}</p>}
                    {result.export_error && <><p>{result.export_error}</p><p style={{whiteSpace: 'pre-wrap'}}>{result.text}</p></>}
                    {result.docx_error && <p>{result.docx_error}</p>}
                    {result.docx_base64 && <WordDownload file={result.docx_base64}/>}
                    {result.ticket && <button className="btn-outline" style={{width: 'auto'}} onClick={() => {
                        setLetter(result);
                        setResult(undefined);
                        setLatexCode('');
                        setPdfData(null);
                    }}>Edit letter</button>}
                </section>}
                {letter && <div ref={workspace} style={{scrollMarginTop: '110px'}}>
                    <LetterWorkspace key={letter.ticket} letter={letter} onDirty={setDirty}/>
                </div>}
                {((isLoading && !letter) || latexCode || pdfData) && (
                    <div className="output-section">
                        {isLoading ? (
                            <AiLoadingState steps={loadingSteps} currentStep={loadingStep} accentColor="#8b5cf6" />
                        ) : (
                            <div className="results-wrapper">
                                <div className="tailor-output-grid">
                                    <div className="panel output-panel glass-card-premium">
                                        <div className="panel-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
                                            <h3 style={{ margin: 0, color: '#8b5cf6' }}>💻 LaTeX Source</h3>
                                            <button onClick={handleDownloadLatex} className="btn-outline" style={{ width: 'auto' }}>
                                                ⬇️ .TEX
                                            </button>
                                        </div>
                                        <textarea 
                                            value={latexCode} 
                                            readOnly
                                            className="code-viewer-premium"
                                            spellCheck={false}
                                        />
                                    </div>

                                    <div className="panel output-panel glass-card-premium">
                                        <div className="panel-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
                                            <h3 style={{ margin: 0, color: '#3b82f6' }}>📄 PDF Preview</h3>
                                            <button onClick={handleDownloadPdf} className="btn-premium" style={{ padding: '0.4rem 1rem', fontSize: '0.9rem', width: 'auto' }}>
                                                ⬇️ Download PDF
                                            </button>
                                        </div>
                                        <div className="pdf-viewer-container-premium">
                                            {pdfData ? (
                                                <object 
                                                    data={URL.createObjectURL(new Blob([new Uint8Array(atob(pdfData).split('').map(c => c.charCodeAt(0)))], { type: 'application/pdf' }))} 
                                                    type="application/pdf" 
                                                    className="pdf-preview-object" 
                                                    aria-label="Cover Letter Preview"
                                                />
                                            ) : (
                                                <div className="pdf-preview-placeholder">
                                                    Preview will appear here
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                </div>
                            </div>
                        )}
                    </div>
                )}
            </div>

            
        </div>
    );
};

export default CoverLetterGeneratorPage;
