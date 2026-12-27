import React, { useState } from 'react';
import axios from 'axios';
import { useNavigate } from 'react-router-dom';
import { FileText, Target, Sparkles, MessageSquare, Copy } from 'lucide-react';



import PdfUploadButton from '../components/PdfUploadButton';
import { useToast } from '../components/Toast';
import { supabase } from '../supabaseClient';
import './ToolPages.css';
import ModelSelector from '../components/ModelSelector';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

interface EvidenceLine {
    requirement: { id: string; term: string; priority: string; excerpt: string };
    status: string;
    source_id?: string;
    phrase?: string;
    source_text?: string;
    verified_months?: number;
}
interface LocalResult {
    mode: 'local' | 'review_required' | 'ai_verified';
    charged_credits?: number;
    fallback_reason?: string;
    restored?: Record<string, string>;
    verified_edits?: { id: string; original: string; text: string }[];
    report?: {
        required_total: number;
        supported_by_profile: number;
        requirements: EvidenceLine[];
        preferred_total?: number;
        preferred_supported?: number;
        visible_before?: number | null;
        visible_after?: number | null;
        formatting_warnings?: string[];
    };
    warnings: string[];
    changes: string[];
    profile_version?: number;
    review_fields?: { id: string; source_path: string; text: string }[];
}

const AiTailorPage: React.FC = () => {
    const navigate = useNavigate();
    const { showToast } = useToast();

    const [resumeText, setResumeText] = useState('');
    const [jobDescription, setJobDescription] = useState('');
    const [originalPages, setOriginalPages] = useState<number>();
    const [layoutMode, setLayoutMode] = useState('preserve');
    const [templateName, setTemplateName] = useState('modern_line');
    const [aiModel, setAiModel] = useState('gemini-4-hydrogen');
    const [aiAvailable, setAiAvailable] = useState(false);
    const [aiConsent, setAiConsent] = useState(false);
    const [v2, setV2] = useState<boolean | null>(null);
    const [versions, setVersions] = useState<Record<string, number>>({});
    const [extendedFormats, setExtendedFormats] = useState(false);
    const [approvedRequest, setApprovedRequest] = useState<Record<string, unknown> | null>(null);
    const [isExportingDocx, setIsExportingDocx] = useState(false);
    const [previewUrl, setPreviewUrl] = useState<string | null>(null);
    const [reviewEdits, setReviewEdits] = useState<NonNullable<LocalResult['verified_edits']>>([]);
    const [restoredEdits, setRestoredEdits] = useState<string[]>([]);
    const [updatingReview, setUpdatingReview] = useState(false);
    const [result, setResult] = useState<LocalResult | null>(null);
    const [fileWarnings, setFileWarnings] = useState<string[]>([]);
    const [pendingStatus, setPendingStatus] = useState<string | null>(null);
    const [isLoading, setIsLoading] = useState(false);
    const [error, setError] = useState('');
    
    const [latexCode, setLatexCode] = useState<string>('');
    const [pdfData, setPdfData] = useState<string | null>(null);
    const [isDragging, setIsDragging] = useState(false);
    
    const [isCompiling, setIsCompiling] = useState(false);
    const [savedResumes, setSavedResumes] = useState<any[]>([]);
    const [selectedResumeId, setSelectedResumeId] = useState<string>('');
    const [autoSelectFeedback, setAutoSelectFeedback] = useState<{name: string, reason: string} | null>(null);

    // Follow-up question state
    const [followUpQuestion, setFollowUpQuestion] = useState('');
    const [followUpAnswer, setFollowUpAnswer] = useState('');
    const [isAnswering, setIsAnswering] = useState(false);

    const copyToClipboard = (text: string, label: string) => {
        navigator.clipboard.writeText(text);
        showToast(`📋 ${label} copied to clipboard!`, 'success');
    };

    const handleFollowUp = async () => {
        if (!followUpQuestion.trim()) return;
        setIsAnswering(true);
        setFollowUpAnswer('');
        try {
            const { data: { session } } = await supabase.auth.getSession();
            const headers = session ? { Authorization: `Bearer ${session.access_token}` } : {};
            
            const response = await axios.post(`${API_BASE_URL}/api/ai/application-question`, {
                tailored_latex: latexCode,
                job_description: jobDescription,
                question: followUpQuestion,
                ai_model: aiModel
            }, { headers });
            
            setFollowUpAnswer(response.data.answer);
        } catch (err: any) {
            console.error("Follow-up error:", err);
            showToast(err.response?.data?.detail || "Failed to generate answer.", "error");
        } finally {
            setIsAnswering(false);
        }
    };

    // --- AUTO-LOAD MASTER RESUMES ---
    React.useEffect(() => {
        const fetchMasterResumes = async () => {
            try {
                const { data: { session } } = await supabase.auth.getSession();
                if (!session) {
                    setV2(false);
                    return;
                }
                const capabilities = await axios.get(API_BASE_URL + '/api/tailor/capabilities')
                    .catch((err) => {
                        if (err.response?.status === 404) return { data: { v2_enabled: false, extended_formats: false, ai_pilot_available: false } };
                        throw err;
                    });
                const local = capabilities.data.v2_enabled === true;
                setV2(local);
                setAiAvailable(local && capabilities.data.ai_pilot_available === true);
                if (local) setTemplateName("one_column");
                setExtendedFormats(capabilities.data.extended_formats === true);
                const res = await axios.get(`${API_BASE_URL}/api/profile/resume`, {
                    headers: { Authorization: `Bearer ${session.access_token}` }
                });
                if (res.data.resumes && res.data.resumes.length > 0) {
                    setSavedResumes(res.data.resumes);
                    if (!local && res.data.resumes.length > 1) {
                        setSelectedResumeId('auto');
                        setResumeText(''); // Auto mode doesn't need to preview a specific text
                    } else if (res.data.resumes.length === 1) {
                        setSelectedResumeId(res.data.resumes[0].id);
                        setResumeText(res.data.resumes[0].resume_text);
                    }
                }
            } catch (err) {
                setError("Could not load tailoring options. Refresh to try again.");
            }
        };
        fetchMasterResumes();
    }, []);

    React.useEffect(() => {
        setResult(null);
        setAutoSelectFeedback(null);
        setApprovedRequest(null);
        setReviewEdits([]);
        setRestoredEdits([]);
        setLatexCode('');
        setPdfData(null);
        setFollowUpAnswer('');
    }, [selectedResumeId, resumeText, jobDescription, templateName, layoutMode]);

    const handleResumeSelection = (e: React.ChangeEvent<HTMLSelectElement>) => {
        const id = e.target.value;
        setSelectedResumeId(id);
        setFileWarnings([]); setOriginalPages(undefined);
        if (id === 'auto') {
            setResumeText(''); // Handled dynamically
        } else if (id) {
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
                if (event.target?.result) {
                    setResumeText(event.target.result as string);
                    setFileWarnings([]); setOriginalPages(undefined);
                }
            };
            reader.readAsText(file);
        } else if (file && file.type === "application/pdf") {
            showToast('For PDF files, please use the "Upload PDF" button above.', 'info');
        } else {
            showToast('Please drop a valid .txt or .json file, or use the Upload PDF button.', 'warning');
        }
    };

    // --- MAIN API CALL WITH TOLL PLAZA ---
    const handleTailorResume = async () => {
        if (!jobDescription.trim()) {
            setError('Please provide the job description.');
            return;
        }
        
        if (selectedResumeId !== 'auto' && !resumeText.trim()) {
            setError('Please provide your resume text or select a saved resume.');
            return;
        }

        setIsLoading(true);
        setError('');
        setResult(null);
        setApprovedRequest(null);
        setReviewEdits([]);
        setRestoredEdits([]);
        setLatexCode('');
        setPdfData(null);
        setAutoSelectFeedback(null);


        try {
            // 🛑 TOLL PLAZA CHECK 1: User Logged in hai?
            const { data: { session } } = await supabase.auth.getSession();
            const user = session?.user;

            if (!user || !session) {
                showToast('You must be logged in to use this AI tool.', 'warning');
                setIsLoading(false);
                setTimeout(() => navigate('/login'), 2000);
                return;
            }

            let finalResumeText = resumeText;
            const headers = {
                'Authorization': `Bearer ${session.access_token}`,
                'Content-Type': 'application/json'
            };

            if (!v2 && selectedResumeId === 'auto' && savedResumes.length > 1) {
                try {
                    const selectRes = await axios.post(`${API_BASE_URL}/api/ai/select-best-resume`, {
                        resumes: savedResumes.map(r => ({ id: r.id, title: r.resume_name, content: r.resume_text })),
                        job_description: jobDescription,
                        ai_model: aiModel
                    }, { headers });
                    
                    const bestId = selectRes.data.best_id;
                    const bestResume = savedResumes.find(r => r.id === bestId);
                    if (bestResume) {
                        finalResumeText = bestResume.resume_text;
                        setAutoSelectFeedback({
                            name: bestResume.resume_name,
                            reason: selectRes.data.reason || "This resume best matched the job description."
                        });
                        showToast(`🤖 AI Selected: ${bestResume.resume_name}`, "success");
                    } else {
                        finalResumeText = savedResumes[0].resume_text;
                    }
                } catch (e) {
                    console.error("Auto-select failed, falling back to first resume", e);
                    finalResumeText = savedResumes[0].resume_text;
                }
            }

            if (!finalResumeText.trim()) {
                setError('No valid resume found to tailor.');
                setIsLoading(false);
                return;
            }

            const payload = { 
                ...(v2 && selectedResumeId ? { resume_id: selectedResumeId, profile_version: versions[selectedResumeId] } : { resume_text: finalResumeText }),
                job_description: jobDescription,
                template_name: templateName,
                ...(v2 ? { layout_mode: layoutMode, original_pages: originalPages, local_only: !aiConsent, processing_consent: aiConsent } : { ai_model: aiModel })
            };
            
            // ✅ API CALL WITH HEADERS
            const requestKey = v2 && aiConsent ? globalThis.crypto?.randomUUID?.() : undefined;
            let timer: ReturnType<typeof setInterval> | undefined;
            let done = false;
            if (requestKey) {
                timer = setInterval(async () => {
                    try {
                        const status = await axios.get(API_BASE_URL + '/api/tailor/status', {
                            headers, params: { request_key: requestKey },
                        });
                        const labels: Record<string, string> = {
                            analyzing: 'Analyzing resume evidence...',
                            claimed: 'Checking the rewrite request...',
                            held: 'Checking available quota...',
                            dispatched: 'Generating and verifying edits...',
                            rendering: 'Rendering the verified resume...',
                        };
                        if (!done && labels[status.data.state]) setPendingStatus(labels[status.data.state]);
                    } catch {
                        // The main request still controls completion.
                    }
                }, 1000);
            }
            let response;
            try {
                response = await axios.post(API_BASE_URL + '/api/ai/tailor', payload, {
                    timeout: 60000,
                    headers: { ...headers, ...(requestKey ? { 'Idempotency-Key': requestKey } : {}) },
                });
            } finally {
                done = true;
                if (timer) clearInterval(timer);
                setPendingStatus(null);
            }

            if (v2 && response.data?.mode) {
                setResult(response.data);
                setReviewEdits(response.data.verified_edits || []);
                if (response.data.mode === 'local' || response.data.mode === 'ai_verified') {
                    setApprovedRequest({
                        ...payload,
                        ...(response.data.profile_version ? { profile_version: response.data.profile_version } : {}),
                    });
                }
                if (response.data.resume_id && response.data.profile_version) {
                    setVersions(current => ({ ...current, [response.data.resume_id]: response.data.profile_version }));
                }
                setLatexCode(response.data.latex_code || '');
                setPdfData(response.data.pdf_base64 || null);
                setIsLoading(false);
            } else if (response.data && response.data.latex_code && response.data.pdf_base64) {
                setLatexCode(response.data.latex_code);
                setPdfData(response.data.pdf_base64);
                setIsLoading(false);
            } else {
                throw new Error("Invalid response format received from server.");
            }
        } catch (err: any) {
            if (err.code === 'ECONNABORTED' || err.code === 'ETIMEDOUT') {
                setError('The server did not respond in time. Your request may still finish. Check History and your credit balance before retrying.');
                setIsLoading(false);
                return;
            }
            
            // ✅ HANDLE EMPTY TOKENS OR EXPIRED SESSIONS (401/402/403)
            if (err.response?.status === 402 || err.response?.status === 401 || err.response?.status === 403) {
                showToast('🚫 Tokens Empty or Session Expired! Redirecting to Premium upgrade...', 'error');
                setIsLoading(false);
                setTimeout(() => navigate('/pricing'), 3000);
                return;
            }

            if (err.response?.status === 429) {
                showToast('Too many requests. Please wait a moment before trying again.', 'warning');
                setIsLoading(false);
                return;
            }

            let finalErrorMessage = "Failed to tailor resume. Ensure backend is running.";
            
            try {
                const detail = err.response?.data?.detail;
                if (detail) {
                    if (Array.isArray(detail)) {
                        finalErrorMessage = detail.map((e: any) => {
                            const location = Array.isArray(e.loc) ? e.loc.join(' -> ') : 'Field';
                            return `${location}: ${e.msg}`;
                        }).join(" | ");
                    } else if (typeof detail === "string") {
                        finalErrorMessage = detail;
                    } else {
                        finalErrorMessage = JSON.stringify(detail);
                    }
                } else if (err.message) {
                    finalErrorMessage = err.message;
                }
            } catch (fallbackError) {
                finalErrorMessage = "An unknown server error occurred.";
            }

            setError(String(finalErrorMessage));
            setIsLoading(false);
        }
    };

    // --- MANUAL RECOMPILE LOGIC ---
    const handleRecompile = async () => {
        if (!latexCode.trim()) return;
        
        setIsCompiling(true);
        setError('');
        
        try {
            // ✅ ADDED: Must grab the session token to pass the backend security gate!
            const { data: { session } } = await supabase.auth.getSession();
            if (!session) {
                setError("Session expired. Please log in again.");
                setIsCompiling(false);
                setTimeout(() => navigate('/login'), 2000);
                return;
            }

            const response = await axios.post(`${API_BASE_URL}/api/ai/compile-only`, 
                { latex_code: latexCode },
                {
                    headers: {
                        'Authorization': `Bearer ${session.access_token}`, // <--- THIS WAS MISSING
                        'Content-Type': 'application/json'
                    }
                }
            );
            
            if (response.data && response.data.pdf_base64) {
                setPdfData(response.data.pdf_base64);
            } else {
                throw new Error("Compilation failed.");
            }
        } catch (err: any) {
            console.error("Compile Error:", err);
            
            if (err.response?.status === 401 || err.response?.status === 403) {
                setError("🚫 Session Expired! Redirecting to login...");
                setTimeout(() => navigate('/login'), 3000);
            } else {
                setError(err.response?.data?.detail || 'LaTeX Compilation failed. Check for missing brackets (}).');
            }
        } finally {
            setIsCompiling(false);
        }
    };

    // --- DOWNLOAD HANDLERS ---
    React.useEffect(() => {
        if (!pdfData) {
            setPreviewUrl(null);
            return;
        }
        const bytes = Uint8Array.from(atob(pdfData), character => character.charCodeAt(0));
        const url = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }));
        setPreviewUrl(url);
        return () => URL.revokeObjectURL(url);
    }, [pdfData]);

    const toggleVerifiedEdit = async (id: string) => {
        if (!approvedRequest || updatingReview) return;
        const restored = restoredEdits.includes(id) ? restoredEdits.filter(item => item !== id) : [...restoredEdits, id];
        setUpdatingReview(true);
        try {
            const { data: { session } } = await supabase.auth.getSession();
            if (!session) throw new Error('Log in to review this resume.');
            const response = await axios.post(API_BASE_URL + '/api/ai/tailor', {
                ...approvedRequest, review_only: true, restore_edit_ids: restored,
            }, { headers: { Authorization: 'Bearer ' + session.access_token } });
            if (!response.data.pdf_base64 || response.data.mode !== 'ai_verified') {
                throw new Error('The verified rewrite is unavailable for review.');
            }
            setRestoredEdits(restored);
            setPdfData(response.data.pdf_base64);
            setLatexCode(response.data.latex_code || '');
        } catch (err: any) {
            showToast(err.response?.data?.detail || err.message || 'Could not render the reviewed resume.', 'error');
        } finally {
            setUpdatingReview(false);
        }
    };

    const handleDownloadDocx = async () => {
        if (!approvedRequest) return;
        setIsExportingDocx(true);
        try {
            const { data: { session } } = await supabase.auth.getSession();
            if (!session) throw new Error('Log in to export this resume.');
            const response = await axios.post(API_BASE_URL + '/api/ai/tailor',
                { ...approvedRequest, export_format: 'docx',
                    ...(result?.mode === 'ai_verified' ? { review_only: true, restore_edit_ids: restoredEdits } : {}) },
                { headers: { Authorization: 'Bearer ' + session.access_token } });
            if (!response.data.docx_base64) throw new Error('The DOCX export needs review.');
            const bytes = Uint8Array.from(atob(response.data.docx_base64), character => character.charCodeAt(0));
            const url = URL.createObjectURL(new Blob([bytes], {
                type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            }));
            const download = document.createElement('a');
            download.href = url;
            download.download = 'tailored-resume.docx';
            download.click();
            window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (err: any) {
            showToast(err.response?.data?.detail || err.message || 'DOCX export failed.', 'error');
        } finally {
            setIsExportingDocx(false);
        }
    };

    const handleDownloadPdf = () => {
        if (!pdfData) return;
        const byteCharacters = atob(pdfData);
        const byteNumbers = new Array(byteCharacters.length);
        for (let i = 0; i < byteCharacters.length; i++) byteNumbers[i] = byteCharacters.charCodeAt(i);
        const blob = new Blob([new Uint8Array(byteNumbers)], { type: 'application/pdf' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'Tailored_Resume.pdf';
        link.click();
    };

    const handleDownloadLatex = () => {
        if (!latexCode) return;
        const blob = new Blob([latexCode], { type: 'text/plain' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = 'Tailored_Resume.tex';
        link.click();
    };

    return (
        <div className="page-container">
            
            
            

            <div className="tool-page-container">
                
                <div className="tool-header">
                    <div className="badge-neutral">
                        <Sparkles size={16} /> AI Optimizer
                    </div>
                    <h1 className="tool-header-title">Resume Tailor</h1>
                    <p className="tool-header-subtitle">Instantly align your resume with any job description. Precision matters.</p>
                    <div style={{ marginTop: '1.5rem', display: 'flex', justifyContent: 'center', zIndex: 10 }}>
                        {v2 === false && <ModelSelector selectedModel={aiModel} onModelChange={setAiModel} />}
                    </div>
                </div>

                <div className="tool-input-grid">
                    <div className="panel glass-panel relative-panel">
                        <div className="panel-header">
                            <h2 className="panel-title">
                                <FileText size={22} color="#67e8f9" /> Your Resume
                            </h2>
                            {!selectedResumeId && (
                                <PdfUploadButton structured={v2 === true} extended={extendedFormats} disabled={isLoading || v2 === null}
                                    onTextExtracted={(text, warnings, pages) => {
                                        setOriginalPages(pages);
                                        setResumeText(text);
                                        setFileWarnings(warnings || []);
                                    }} />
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
                                    {!v2 && savedResumes.length > 1 && (
                                        <option value="auto">🤖 Auto-Select Best Resume</option>
                                    )}
                                    {savedResumes.map(r => (
                                        <option key={r.id} value={r.id}>{r.resume_name}</option>
                                    ))}
                                    <option value="">-- Upload / Paste Custom Resume --</option>
                                </select>
                            </div>
                        )}

                        {selectedResumeId === 'auto' ? (
                            <div style={{ padding: '2rem', textAlign: 'center', backgroundColor: 'rgba(56, 189, 248, 0.1)', border: '1px solid #38bdf8', borderRadius: '12px', flexGrow: 1, display: 'flex', flexDirection: 'column', justifyContent: 'center', marginTop: '1rem' }}>
                                <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>🤖</div>
                                <h3 style={{ color: '#38bdf8', margin: '0 0 10px 0' }}>AI Auto-Select</h3>
                                <p style={{ color: '#94a3b8', fontSize: '0.9rem', margin: 0 }}>We will automatically evaluate your vault and select the best matching resume for the job description you provide.</p>
                            </div>
                        ) : selectedResumeId ? (
                            <div style={{ padding: '2rem', textAlign: 'center', backgroundColor: 'rgba(16, 185, 129, 0.1)', border: '1px solid #10b981', borderRadius: '12px', flexGrow: 1, display: 'flex', flexDirection: 'column', justifyContent: 'center', marginTop: '1rem' }}>
                                <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>✅</div>
                                <h3 style={{ color: '#10b981', margin: '0 0 10px 0' }}>Using Saved Resume</h3>
                                <p style={{ color: '#94a3b8', fontSize: '0.9rem', margin: 0 }}>{v2 ? "This resume will be matched locally." : "This resume will be sent to AI."}</p>
                            </div>
                        ) : (
                            <textarea
                                className={`premium-textarea drop-zone ${isDragging ? 'drag-active' : ''}`}
                                value={resumeText}
                                onChange={(e) => { setResumeText(e.target.value); setFileWarnings([]); setOriginalPages(undefined); }}
                                onDragOver={handleDragOver}
                                onDragLeave={handleDragLeave}
                                onDrop={handleDrop}
                                placeholder='Paste your resume text, or click "Upload PDF" above to extract text from a PDF file...'
                                disabled={isLoading}
                                style={{ flexGrow: 1 }}
                            />
                        )}
                    </div>
                    <div className="panel glass-panel">
                        <div className="panel-header">
                            <h2 className="panel-title" style={{ marginBottom: 0 }}>
                                <Target size={22} color="#67e8f9" /> Target Job Description
                            </h2>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                <label style={{ color: 'var(--text-secondary)', fontSize: '0.85rem', textTransform: 'uppercase', letterSpacing: '1px' }}>
                                    Template:
                                </label>
                                <select 
                                    className="premium-select" 
                                    style={{ padding: '0.4rem 0.8rem', cursor: 'pointer', fontSize: '0.9rem', width: '150px' }}
                                    value={templateName}
                                    onChange={(e) => setTemplateName(e.target.value)}
                                    disabled={isLoading}
                                >
                                    {v2 && <option value="base_template">Base</option>}
                                    <option value="modern_line" style={{ color: 'black' }}>Modern Line</option>
                                    <option value="classic" style={{ color: 'black' }}>Classic</option>
                                    <option value="professional" style={{ color: 'black' }}>Professional</option>
                                    <option value="elegant" style={{ color: 'black' }}>Elegant</option>
                                    <option value="one_column" style={{ color: 'black' }}>One Column</option>
                                </select>
                            </div>
                        </div>
                        {v2 && (
                            <label>Layout
                                <select className="premium-select" value={layoutMode} disabled={isLoading}
                                    onChange={event => setLayoutMode(event.target.value)}>
                                    <option value="preserve">Preserve length</option>
                                    <option value="one_page">One page</option>
                                    <option value="two_page">Two pages</option>
                                    <option value="extended_cv">Extended CV</option>
                                </select>
                            </label>
                        )}
                        <textarea
                            className="premium-textarea"
                            value={jobDescription}
                            onChange={(e) => setJobDescription(e.target.value)}
                            placeholder="Paste the target JD here..."
                            disabled={isLoading}
                        />
                    </div>
                </div>

                {aiAvailable && (
                    <label>
                        <input type="checkbox" checked={aiConsent} disabled={isLoading}
                            onChange={(event) => setAiConsent(event.target.checked)} />
                        Send selected resume evidence and job requirements to Gemini for tailoring.
                        Verified AI exports cost 3 credits. Local optimization is free.
                    </label>
                )}

                <div className="action-row" style={{ margin: '3rem 0', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '1.5rem' }}>
                    <button 
                        className="btn-premium pulse-glow massive-btn" 
                        onClick={handleTailorResume} 
                        disabled={v2 === null || isLoading || fileWarnings.length > 0 || !jobDescription.trim()}
                        style={{ padding: '1.2rem 3rem', fontSize: '1.2rem', borderRadius: '50px' }}
                    >
                        {isLoading ? 'Processing Pipeline...' : 'Tailor My Resume 🚀'}
                    </button>
                    {error && <div role="alert" className="error-status" style={{ marginTop: '1rem', fontSize: '1.1rem' }}>{error}</div>}
                </div>

                {autoSelectFeedback && !isLoading && (
                    <div style={{ backgroundColor: 'rgba(56, 189, 248, 0.1)', border: '1px solid #38bdf8', borderRadius: '12px', padding: '1.5rem', marginBottom: '2rem', textAlign: 'left', display: 'flex', alignItems: 'flex-start', gap: '1rem' }}>
                        <div style={{ fontSize: '2rem' }}>💡</div>
                        <div>
                            <h4 style={{ color: '#38bdf8', margin: '0 0 0.5rem 0' }}>Auto-Selected: {autoSelectFeedback.name}</h4>
                            <p style={{ color: '#94a3b8', margin: 0, fontSize: '0.95rem', lineHeight: '1.5' }}>{autoSelectFeedback.reason}</p>
                        </div>
                    </div>
                )}

                {fileWarnings.length > 0 && (
                    <div role="alert">
                        <p>Correct the imported text before tailoring.</p>
                        <ul>{fileWarnings.map((warning, i) => <li key={i}>{warning}</li>)}</ul>
                    </div>
                )}
                {result && (
                    <section className="panel glass-panel" aria-label="Evidence report">
                        <h2>{result.mode === 'ai_verified' ? 'Verified AI rewrite' : result.mode === 'local' ? 'Local optimization' : 'Review required'}</h2>
                        {result.profile_version && <p>Profile revision {result.profile_version}</p>}
                        {result.report && result.report.required_total > 0 && (
                            <p>{result.report.supported_by_profile} of {result.report.required_total} required qualifications supported by the profile</p>
                        )}
                        {!!result.report?.preferred_total && (
                            <p>{result.report.preferred_supported} of {result.report.preferred_total} preferred qualifications supported by the profile</p>
                        )}
                        {result.report?.visible_after != null && result.report.visible_before != null && (
                            <p>Required qualifications visible in the source {result.report.visible_before} · In the exported PDF {result.report.visible_after}</p>
                        )}
                        {result.report && (result.report.requirements.length > 0 ?
                            <ul>{result.report.requirements.map(({ requirement, status, source_id, phrase, source_text, verified_months }) => (
                                <li key={requirement.id}>
                                    <strong>{requirement.term}</strong> ({requirement.priority}) · {status}
                                    {phrase && source_id && <span> · <q>{phrase}</q> ({source_id})</span>}
                                    {verified_months != null && <div>{verified_months} verified months in scope</div>}
                                    <div>{requirement.excerpt}</div>
                                    {source_text && <blockquote>{source_text}</blockquote>}
                                </li>
                            ))}</ul> : <p>Insufficient JD detail.</p>)}
                        {result.changes?.map((change, i) => <p key={i}>{change}</p>)}
                        {result.warnings?.map((warning, i) => {
                            const field = result.review_fields?.find(item =>
                                warning.startsWith(item.id + ':') || warning.startsWith(item.source_path + ':'));
                            return <p key={i}>{warning} {field && <q>{field.text}</q>}</p>;
                        })}
                        {result.report?.formatting_warnings?.map(warning => <p key={warning}>{warning}</p>)}
                        {result.fallback_reason && <p>The AI rewrite was unavailable. Review the local result below.</p>}
                        {Object.entries(result.restored || {}).map(([id, reason]) => (
                            <p key={id}>{id} · {reason}</p>
                        ))}
                        {reviewEdits.map(edit => (
                            <details key={edit.id}>
                                <summary>Compare rewritten text</summary>
                                <p>Original {edit.original || 'No summary'}</p>
                                <p>Rewrite {edit.text}</p>
                                <button type="button" disabled={updatingReview} onClick={() => toggleVerifiedEdit(edit.id)}>
                                    {restoredEdits.includes(edit.id) ? 'Use rewrite' : 'Restore original'}
                                </button>
                            </details>
                        ))}
                        <p>{result.charged_credits ? result.charged_credits + ' app credits charged.' : 'No app credits charged.'}</p>
                        {extendedFormats && approvedRequest && (
                            <button className="btn-outline" onClick={handleDownloadDocx} disabled={isExportingDocx}>
                                {isExportingDocx ? 'Preparing DOCX?' : 'Download DOCX'}
                            </button>
                        )}
                    </section>
                )}

                {(isLoading || latexCode || pdfData) && (
                    <div className="output-section">
                        {isLoading ? (
                            <p role="status">{pendingStatus || "Preparing your resume..."}</p>
                        ) : (
                            <div className="results-wrapper">
                                <div className="tailor-output-grid">
                                    <div className="panel output-panel glass-card-premium">
                                        <div className="panel-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
                                            <h3 style={{ margin: 0, color: 'var(--accent-cyan)' }}>💻 LaTeX Source</h3>
                                            <div style={{display: 'flex', gap: '10px'}}>
                                                <button 
                                                    onClick={() => copyToClipboard(latexCode, 'LaTeX Source')} 
                                                    className="btn-outline"
                                                    title="Copy LaTeX"
                                                >
                                                    <Copy size={16} style={{ marginRight: '5px' }} /> Copy
                                                </button>
                                                <button 
                                                    onClick={handleRecompile} 
                                                    disabled={isCompiling} 
                                                    className="btn-outline"
                                                    style={{ borderColor: '#f59e0b', color: '#f59e0b' }}
                                                >
                                                    {isCompiling ? '🔄 Compiling...' : '🔄 Recompile PDF'}
                                                </button>
                                                <button onClick={handleDownloadLatex} className="btn-outline">
                                                    ⬇️ .TEX
                                                </button>
                                            </div>
                                        </div>
                                        <textarea 
                                            value={latexCode} 
                                            onChange={(e) => { setLatexCode(e.target.value); setResult(null); setApprovedRequest(null); setReviewEdits([]); setRestoredEdits([]); }}
                                            className="code-viewer-premium"
                                            spellCheck={false}
                                        />
                                    </div>

                                    <div className="panel output-panel glass-card-premium">
                                        <div className="panel-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
                                            <h3 style={{ margin: 0, color: 'var(--accent-purple)' }}>📄 PDF Preview</h3>
                                            <button onClick={handleDownloadPdf} className="btn-premium" style={{ padding: '0.4rem 1rem', fontSize: '0.9rem', width: 'auto' }}>
                                                ⬇️ Download PDF
                                            </button>
                                        </div>
                                        <div className="pdf-viewer-container-premium">
                                            {previewUrl ? (
                                                <object 
                                                    data={previewUrl}
                                                    type="application/pdf" 
                                                    className="pdf-preview-object" 
                                                    aria-label="Tailored Resume Preview"
                                                />
                                            ) : (
                                                <div className="pdf-preview-placeholder">
                                                    {isCompiling ? 'Compiling new PDF...' : 'Preview will appear here'}
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                </div>

                                {/* New Follow-Up Question Section */}
                                <div className="follow-up-section glass-card-premium" style={{ marginTop: '2rem', padding: '2rem' }}>
                                    <h3 style={{ marginTop: 0, color: 'var(--accent-purple)' }}>
                                        <MessageSquare size={20} style={{ display: 'inline', marginRight: '8px', verticalAlign: 'middle' }} />
                                        Job Application Q&A
                                    </h3>
                                    <p style={{ color: 'var(--text-secondary)', marginBottom: '1rem' }}>
                                        Does the application ask specific questions? (e.g. "Describe a complex project" or "Why are you a good fit?") Ask here, and we'll answer it using your tailored resume and the job description.
                                    </p>
                                    <textarea 
                                        className="premium-textarea"
                                        value={followUpQuestion}
                                        onChange={(e) => setFollowUpQuestion(e.target.value)}
                                        placeholder="Type the application question here..."
                                        style={{ width: '100%', minHeight: '80px', marginBottom: '1rem', resize: 'vertical' }}
                                        disabled={isAnswering}
                                    />
                                    <button 
                                        className="btn-outline" 
                                        onClick={handleFollowUp}
                                        disabled={isAnswering || !followUpQuestion.trim()}
                                    >
                                        {isAnswering ? 'Generating Answer...' : 'Generate Answer'}
                                    </button>
                                    
                                    {followUpAnswer && (
                                        <div style={{ marginTop: '1.5rem', padding: '1.5rem', background: 'rgba(0,0,0,0.3)', borderRadius: '8px', border: '1px solid rgba(255,255,255,0.1)', position: 'relative' }}>
                                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '10px' }}>
                                                <h4 style={{ margin: 0, color: 'var(--accent-cyan)' }}>Generated Answer:</h4>
                                                <button 
                                                    onClick={() => copyToClipboard(followUpAnswer, 'Answer')} 
                                                    className="btn-outline" 
                                                    style={{ padding: '0.3rem 0.6rem', fontSize: '0.8rem', display: 'flex', alignItems: 'center', gap: '5px' }}
                                                    title="Copy Answer"
                                                >
                                                    <Copy size={14} /> Copy
                                                </button>
                                            </div>
                                            <p style={{ whiteSpace: 'pre-wrap', margin: 0, color: '#e2e8f0', lineHeight: 1.6, fontSize: '0.95rem' }}>{followUpAnswer}</p>
                                        </div>
                                    )}
                                </div>
                            </div>
                        )}
                    </div>
                )}
            </div>
            
        </div>
    );
};

export default AiTailorPage;
