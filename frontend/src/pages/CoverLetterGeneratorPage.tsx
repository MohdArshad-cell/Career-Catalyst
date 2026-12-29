import React, { useState } from 'react';
import axios from 'axios';
import { useNavigate } from 'react-router-dom';



import PdfUploadButton from '../components/PdfUploadButton';
import AiLoadingState from '../components/AiLoadingState';
import { useToast } from '../components/Toast';
import { supabase } from '../supabaseClient';
import { Mail, FileText, Target } from 'lucide-react';
import './ToolPages.css';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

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
        const fetchMasterResumes = async () => {
            try {
                const { data: { session } } = await supabase.auth.getSession();
                if (!session) return;
                const res = await axios.get(`${API_BASE_URL}/api/profile/resume`, {
                    headers: { Authorization: `Bearer ${session.access_token}` }
                });
                if (res.data.resumes && res.data.resumes.length > 0) {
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
    const handleGenerateCoverLetter = async () => {
        if (!resumeText.trim() || !jobDescription.trim()) {
            setError('Please provide both your resume and the job description.');
            return;
        }
        
        setIsLoading(true);
        setError('');
        setLatexCode('');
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

            // ⚠️ DOUBLE DEDUCTION FIX: Manual /api/deduct-token call removed.
            // Backend gatekeeper will automatically check balance and deduct exactly 1 token upon success.

            // ✅ Start Loading Animation
            stepInterval = setInterval(() => {
                setLoadingStep(prev => prev < 2 ? prev + 1 : prev);
            }, 3000);

            const selected = savedResumes.find(r => r.id === selectedResumeId);
            const payload = { resume_text: resumeText, job_description: jobDescription,
                source_revision: selected ? selected.id + '/' + (selected.tailor_source_version ?? '') : undefined };
            
            // ✅ API CALL WITH HEADERS: Sending the session token to the FastAPI Gatekeeper
            const response = await axios.post(`${API_BASE_URL}/api/ai/coverletter`, payload, {
                headers: {
                    'Authorization': `Bearer ${session.access_token}`,
                    'Idempotency-Key': crypto.randomUUID(),
                    'Content-Type': 'application/json'
                }
            });
            
            if (stepInterval) clearInterval(stepInterval); 
            
            if (response.data && response.data.cover_letter && response.data.cover_letter.pdf_base64) {
                setLatexCode(response.data.cover_letter.latex_code);
                setPdfData(response.data.cover_letter.pdf_base64);
                showToast(response.data.cover_letter.cached ? 'Reopened without an additional charge.' : 'Letter ready.', 'success');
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
                showToast('Too many requests. Please wait a moment before trying again.', 'warning');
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
                    <h1 className="tool-header-title">AI Cover Letter Generator</h1>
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
                            onChange={(e) => setJobDescription(e.target.value)}
                            placeholder="Paste the target JD here..."
                            disabled={isLoading}
                        />
                    </div>
                </div>

                {warnings.length > 0 && <aside className="panel glass-panel">
                    {warnings.map(note => <p key={note}>{note}</p>)}
                    <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>
                        I reviewed the extracted text and corrected any issues.</label>
                </aside>}
                <div className="action-row text-center" style={{ margin: '3rem 0' }}>
                    <p>Gemini receives redacted resume evidence and job details. Reopen the same dated letter within one hour for free.</p>
                    <button 
                        className="btn-premium pulse-glow massive-btn" 
                        onClick={handleGenerateCoverLetter} 
                        disabled={isLoading || (!!warnings.length && !confirmed) || !resumeText.trim() || !jobDescription.trim()}
                        style={{ padding: '1.2rem 3rem', fontSize: '1.2rem', borderRadius: '50px', background: 'linear-gradient(135deg, #8b5cf6, #3b82f6)' }}
                    >
                        {isLoading ? 'Drafting Letter...' : 'Generate letter · 1 credit'}
                    </button>
                    {error && <div className="error-status" style={{ marginTop: '1rem', fontSize: '1.1rem' }}>{error}</div>}
                </div>

                {(isLoading || latexCode || pdfData) && (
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
