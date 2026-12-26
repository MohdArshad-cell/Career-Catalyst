import React, { useState } from 'react';
import axios from 'axios';
import { useNavigate } from 'react-router-dom';



import PdfUploadButton from '../components/PdfUploadButton';
import AiLoadingState from '../components/AiLoadingState';
import { useToast } from '../components/Toast';
import { supabase } from '../supabaseClient';
import { FileText, Target, Flame, AlertTriangle, Briefcase, Activity, ShieldAlert, Crosshair } from 'lucide-react';
import './ToolPages.css';
import ModelSelector from '../components/ModelSelector';

import { Radar, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer } from 'recharts';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

const loadingSteps = [
    "⏳ Parsing Resume & Job Description...",
    "🧠 Executing Semantic NLP Analysis...",
    "🔎 Identifying Red Flags & Gaps...",
    "🔥 Generating Brutal Constructive Roasts..."
];

// 🚀 UPDATED INTERFACES: Perfectly matches the new Pydantic structure
interface RoastDetail {
    weak_bullet: string;
    critique: string;
    rewrite: string;
}

interface DimensionScores {
    keyword_match: number | null;
    metrics: number | null;
    brevity: number | null;
    action_verbs: number | null;
}

interface DangerZone {
    question: string;
    reasoning: string;
}

interface TaskVsImpact {
    tasks_percentage: number;
    impact_percentage: number;
    feedback: string;
}

interface SeniorityAlignment {
    jd_required_yoe: string;
    resume_yoe: string;
    alignment_feedback: string;
}

interface JdQuality {
    is_generic: boolean;
    missing_context: string[];
    strategy_suggestion: string;
}

interface EvaluationData {
    score: number | null;
    dimension_scores: DimensionScores;
    red_flags: string[];
    missing_keywords: string[];
    constructive_roasts: RoastDetail[];
    keyword_context_warnings?: string[];
    interview_danger_zones?: DangerZone[];
    task_vs_impact?: TaskVsImpact;
    seniority_alignment?: SeniorityAlignment;
    jd_quality?: JdQuality;
}

const AtsEvaluatorPage: React.FC = () => {
    const navigate = useNavigate();
    const { showToast } = useToast();

    const [resumeText, setResumeText] = useState('');
    const [jobDescription, setJobDescription] = useState('');
    const [evaluationResult, setEvaluationResult] = useState<EvaluationData | null>(null);

    const [isLoading, setIsLoading] = useState(false);
    const [loadingStep, setLoadingStep] = useState(0);
    const [error, setError] = useState('');
    const [isDragging, setIsDragging] = useState(false);
    const [copyState, setCopyState] = useState<{ [key: number]: string }>({});
    const [aiModel, setAiModel] = useState('gemini-4-hydrogen');
    
    const [savedResumes, setSavedResumes] = useState<any[]>([]);
    const [selectedResumeId, setSelectedResumeId] = useState<string>('');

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
                    // Select the first one by default
                    setSelectedResumeId(res.data.resumes[0].id);
                    setResumeText(res.data.resumes[0].resume_text);
                }
            } catch (err) {
                console.error("Failed to load master resumes", err);
            }
        };
        fetchMasterResumes();
    }, []);

    const handleResumeSelection = (e: React.ChangeEvent<HTMLSelectElement>) => {
        const id = e.target.value;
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
                if (event.target?.result) setResumeText(event.target.result as string);
            };
            reader.readAsText(file);
        } else if (file && file.type === "application/pdf") {
            showToast('For PDF files, please use the "Upload PDF" button above.', 'info');
        } else {
            showToast('Please drop a valid .txt or .json file, or use the Upload PDF button.', 'warning');
        }
    };

    const handleCopyRewrite = (text: string, idx: number) => {
        navigator.clipboard.writeText(text);
        setCopyState(prev => ({ ...prev, [idx]: '✅ Copied!' }));
        setTimeout(() => {
            setCopyState(prev => ({ ...prev, [idx]: '📋 Copy' }));
        }, 2000);
    };

    // --- MAIN API CALL ---
    const handleEvaluateResume = async () => {
        if (!resumeText.trim() || !jobDescription.trim()) {
            setError('Please provide both your resume and the job description.');
            return;
        }

        setIsLoading(true);
        setError('');
        setEvaluationResult(null);
        setLoadingStep(0);

        let stepInterval: any = null;

        try {
            const { data: { session } } = await supabase.auth.getSession();
            const user = session?.user;

            if (!user || !session) {
                showToast('You must be logged in to use this AI tool.', 'warning');
                setIsLoading(false);
                setTimeout(() => navigate('/login'), 2000);
                return;
            }

            stepInterval = setInterval(() => {
                setLoadingStep(prev => prev < 3 ? prev + 1 : prev);
            }, 3000);

            const payload = { resume_text: resumeText, job_description: jobDescription, ai_model: aiModel };

            const response = await axios.post(`${API_BASE_URL}/api/ai/evaluate`, payload, {
                headers: {
                    'Authorization': `Bearer ${session.access_token}`,
                    'Content-Type': 'application/json'
                }
            });

            if (stepInterval) clearInterval(stepInterval);

            if (response.data) {
                const payloadData = response.data.evaluation_result || response.data;
                setEvaluationResult(payloadData);
            } else {
                throw new Error("Invalid JSON format received from server.");
            }
        } catch (err: any) {
            if (stepInterval) clearInterval(stepInterval);
            console.error("Error evaluating resume:", err);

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

            setError(err.response?.data?.detail || 'Failed to evaluate resume. Ensure backend is running.');
        } finally {
            setIsLoading(false);
        }
    };

    const getScoreColor = (score: number) => {
        if (score >= 80) return '#10b981'; // Green
        if (score >= 60) return '#f59e0b'; // Yellow
        return '#ef4444'; // Red
    };

    return (
        <div className="page-container">
            
            
            

            <div className="tool-page-container">

                <div className="tool-header">
                    <div className="badge-neutral">
                        <Flame size={16} /> Enterprise ATS Engine
                    </div>
                    <h1 className="tool-header-title">Resume Evaluator</h1>
                    <p className="tool-header-subtitle">Review the evidence and writing factors used in this evaluation.</p>
                    <div style={{ marginTop: '1.5rem', display: 'flex', justifyContent: 'center', zIndex: 10 }}>
                        <ModelSelector selectedModel={aiModel} onModelChange={setAiModel} />
                    </div>
                </div>

                <div className="tool-input-grid">
                    <div className="panel glass-card-premium relative-panel">
                        <div className="panel-header">
                            <h2 className="panel-title">
                                <FileText size={22} color="#67e8f9" /> Your Resume (Text, JSON, or PDF)
                            </h2>
                            {!selectedResumeId && (
                                <PdfUploadButton onTextExtracted={(text) => setResumeText(text)} disabled={isLoading} />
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
                                <p style={{ color: '#94a3b8', fontSize: '0.9rem', margin: 0 }}>This resume will be sent to the AI automatically.</p>
                            </div>
                        ) : (
                            <textarea
                                className={`premium-textarea drop-zone ${isDragging ? 'drag-active' : ''}`}
                                value={resumeText}
                                onChange={(e) => setResumeText(e.target.value)}
                                onDragOver={handleDragOver}
                                onDragLeave={handleDragLeave}
                                onDrop={handleDrop}
                                placeholder='Paste your resume text, or click "Upload PDF" above...'
                                disabled={isLoading}
                                style={{ flexGrow: 1 }}
                            />
                        )}
                    </div>
                    <div className="panel glass-card-premium">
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

                <div className="action-row" style={{ margin: '3rem 0', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '1.5rem' }}>
                    <button
                        className="btn-premium pulse-glow massive-btn"
                        onClick={handleEvaluateResume}
                        disabled={isLoading || !resumeText.trim() || !jobDescription.trim()}
                        style={{ padding: '1.2rem 3rem', fontSize: '1.2rem', borderRadius: '50px', background: 'linear-gradient(135deg, #ef4444, #f59e0b)' }}
                    >
                        {isLoading ? 'Running ATS Scanner...' : 'Evaluate My Resume 🔥'}
                    </button>
                    {error && <div className="error-status" style={{ marginTop: '1rem', fontSize: '1.1rem' }}>{error}</div>}
                </div>

                {(isLoading || evaluationResult) && (
                    <div className="output-section">
                        {isLoading ? (
                            <AiLoadingState steps={loadingSteps} currentStep={loadingStep} accentColor="#ef4444" />
                        ) : evaluationResult && (
                            <div className="dashboard-wrapper">
                                {/* JD QUALITY STRATEGY ALERT */}
                                {evaluationResult.jd_quality?.is_generic && (
                                    <div className="panel glass-card-premium" style={{ marginBottom: '2rem', border: '1px solid #f59e0b', background: 'rgba(245, 158, 11, 0.05)' }}>
                                        <h2 className="panel-title" style={{ color: '#f59e0b', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                            <AlertTriangle size={24} /> Warning: Generic/Misaligned Job Description Detected
                                        </h2>
                                        <div style={{ marginTop: '1rem', color: '#fcd34d', fontSize: '1rem', lineHeight: '1.6' }}>
                                            <p style={{ marginBottom: '10px' }}>This job description lacks specific technical requirements or is poorly written.</p>
                                            
                                            <div style={{ marginBottom: '12px' }}>
                                                <strong>Missing Context:</strong>
                                                <ul style={{ paddingLeft: '20px', marginTop: '4px', marginBottom: 0 }}>
                                                    {evaluationResult.jd_quality.missing_context?.map((ctx: string, i: number) => (
                                                        <li key={i}>{ctx}</li>
                                                    ))}
                                                </ul>
                                            </div>

                                            <div style={{ padding: '12px', background: 'rgba(245, 158, 11, 0.15)', borderRadius: '8px', borderLeft: '4px solid #f59e0b' }}>
                                                <strong>💡 Application Strategy:</strong><br/>
                                                {evaluationResult.jd_quality.strategy_suggestion}
                                            </div>
                                        </div>
                                    </div>
                                )}
                                
                                {/* SCORE & RED FLAGS ROW */}
                                <div className="tool-input-grid" style={{ marginBottom: '2rem', gridTemplateColumns: '1fr 1.5fr 1fr' }}>

                                    {/* ATS SCORE PANEL */}
                                    <div className="panel glass-card-premium-premium" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', textAlign: 'center' }}>
                                        <h2 className="panel-title">Resume Evaluation</h2>
                                        {evaluationResult.score === null ? <p>Insufficient qualification evidence to calculate a score.</p> : <div style={{
                                            width: '140px', height: '140px', borderRadius: '50%',
                                            display: 'flex', alignItems: 'center', justifyContent: 'center',
                                            border: `8px solid ${getScoreColor(evaluationResult.score)}`,
                                            fontSize: '3rem', fontWeight: '800', color: '#fff',
                                            boxShadow: `0 0 30px ${getScoreColor(evaluationResult.score)}40`,
                                            marginTop: '1rem',
                                            transition: 'stroke-dashoffset 1s ease-in-out'
                                        }}>
                                            {evaluationResult.score}%
                                        </div>}
                                        <button
                                            onClick={() => navigate('/ai-tailor')}
                                            className="btn-premium pulse-glow"
                                            style={{ marginTop: '1.5rem', padding: '0.6rem 1.2rem', fontSize: '0.9rem' }}
                                        >
                                            Tailor My Resume 🚀
                                        </button>
                                    </div>

                                    {/* RADAR CHART PANEL */}
                                    <div className="panel glass-card-premium" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                                        <h2 className="panel-title">Skill Dimensions</h2>
                                        <div style={{ width: '100%', height: '220px', marginTop: '10px' }}>
                                            <ResponsiveContainer width="100%" height="100%">
                                                <RadarChart cx="50%" cy="50%" outerRadius="70%" data={[
                                                    { subject: 'Keywords', A: evaluationResult.dimension_scores.keyword_match, fullMark: 100 },
                                                    { subject: 'Metrics', A: evaluationResult.dimension_scores.metrics, fullMark: 100 },
                                                    { subject: 'Brevity', A: evaluationResult.dimension_scores.brevity, fullMark: 100 },
                                                    { subject: 'Action Verbs', A: evaluationResult.dimension_scores.action_verbs, fullMark: 100 },
                                                ].filter(item => item.A !== null)}>
                                                    <PolarGrid stroke="rgba(255,255,255,0.2)" />
                                                    <PolarAngleAxis dataKey="subject" tick={{ fill: 'var(--text-secondary)', fontSize: 12 }} />
                                                    <Radar name="Resume" dataKey="A" stroke="#00e5ff" fill="#00e5ff" fillOpacity={0.4} />
                                                </RadarChart>
                                            </ResponsiveContainer>
                                        </div>
                                    </div>

                                    {/* RED FLAGS PANEL */}
                                    <div className="panel glass-card-premium" style={{ borderLeft: '4px solid #ef4444' }}>
                                        <h2 className="panel-title" style={{ color: '#ef4444' }}>🚩 Dealbreakers</h2>
                                        {evaluationResult.red_flags.length > 0 ? (
                                            <ul style={{ color: '#fca5a5', paddingLeft: '20px', lineHeight: '1.5', fontSize: '0.95rem', margin: 0 }}>
                                                {evaluationResult.red_flags.map((flag, idx) => (
                                                    <li key={idx} style={{ marginBottom: '8px' }}>{flag}</li>
                                                ))}
                                            </ul>
                                        ) : (
                                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', color: '#10b981', fontSize: '1.1rem', fontWeight: 'bold' }}>
                                                ✅ No red flags!
                                            </div>
                                        )}
                                    </div>
                                </div>

                                {/* 🔥 NEW DATA ROW 🔥 */}
                                <div className="tool-input-grid" style={{ marginBottom: '2rem', gridTemplateColumns: '1fr 1fr 1fr' }}>
                                    
                                    {/* 1. Seniority Alignment */}
                                    {evaluationResult.seniority_alignment && (
                                        <div className="panel glass-card-premium" style={{ borderTop: '4px solid #f59e0b' }}>
                                            <h2 className="panel-title" style={{ color: '#f59e0b', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                <Briefcase size={20} /> Seniority & YOE
                                            </h2>
                                            <div style={{ marginTop: '1rem', background: 'rgba(0,0,0,0.2)', padding: '1rem', borderRadius: '8px' }}>
                                                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '8px' }}>
                                                    <span style={{ color: 'var(--text-secondary)' }}>JD Requires:</span>
                                                    <span style={{ color: '#00e5ff', fontWeight: 'bold' }}>{evaluationResult.seniority_alignment.jd_required_yoe}</span>
                                                </div>
                                                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '12px' }}>
                                                    <span style={{ color: 'var(--text-secondary)' }}>Your Resume:</span>
                                                    <span style={{ color: '#f59e0b', fontWeight: 'bold' }}>{evaluationResult.seniority_alignment.resume_yoe}</span>
                                                </div>
                                                <div style={{ padding: '10px', background: 'rgba(245, 158, 11, 0.1)', color: '#fcd34d', fontSize: '0.9rem', borderRadius: '6px', borderLeft: '3px solid #f59e0b' }}>
                                                    {evaluationResult.seniority_alignment.alignment_feedback}
                                                </div>
                                            </div>
                                        </div>
                                    )}

                                    {/* 2. Task vs Impact */}
                                    {evaluationResult.task_vs_impact && (
                                        <div className="panel glass-card-premium" style={{ borderTop: '4px solid #10b981' }}>
                                            <h2 className="panel-title" style={{ color: '#10b981', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                <Activity size={20} /> Task vs Impact
                                            </h2>
                                            <div style={{ marginTop: '1rem' }}>
                                                <div style={{ display: 'flex', width: '100%', height: '24px', borderRadius: '12px', overflow: 'hidden', marginBottom: '12px' }}>
                                                    <div style={{ width: `${evaluationResult.task_vs_impact.impact_percentage}%`, background: '#10b981', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#000', fontSize: '0.8rem', fontWeight: 'bold' }}>
                                                        {evaluationResult.task_vs_impact.impact_percentage}% Impact
                                                    </div>
                                                    <div style={{ width: `${evaluationResult.task_vs_impact.tasks_percentage}%`, background: '#64748b', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: '0.8rem' }}>
                                                        {evaluationResult.task_vs_impact.tasks_percentage}% Task
                                                    </div>
                                                </div>
                                                <p style={{ color: '#a7f3d0', fontSize: '0.9rem', lineHeight: '1.4' }}>
                                                    {evaluationResult.task_vs_impact.feedback}
                                                </p>
                                            </div>
                                        </div>
                                    )}

                                    {/* 3. Anti-Stuffing */}
                                    {evaluationResult.keyword_context_warnings && (
                                        <div className="panel glass-card-premium" style={{ borderTop: '4px solid #f43f5e' }}>
                                            <h2 className="panel-title" style={{ color: '#f43f5e', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                                <ShieldAlert size={20} /> Anti-Stuffing Check
                                            </h2>
                                            <div style={{ marginTop: '1rem' }}>
                                                {evaluationResult.keyword_context_warnings.length > 0 ? (
                                                    <ul style={{ color: '#fda4af', paddingLeft: '20px', lineHeight: '1.5', fontSize: '0.9rem', margin: 0 }}>
                                                        {evaluationResult.keyword_context_warnings.map((warn, idx) => (
                                                            <li key={idx} style={{ marginBottom: '8px' }}>{warn}</li>
                                                        ))}
                                                    </ul>
                                                ) : (
                                                    <div style={{ color: '#10b981', fontSize: '0.95rem', display: 'flex', alignItems: 'center', gap: '8px', padding: '10px', background: 'rgba(16, 185, 129, 0.1)', borderRadius: '6px' }}>
                                                        ✅ Keywords are naturally integrated into experience!
                                                    </div>
                                                )}
                                            </div>
                                        </div>
                                    )}
                                </div>

                                {/* KEYWORDS ROW */}
                                <div className="panel glass-card-premium-premium" style={{ marginBottom: '2rem' }}>
                                    <h2 className="panel-title" style={{ color: '#00e5ff' }}>🔍 Missing Keywords (Semantic Gap)</h2>
                                    <div style={{ background: 'rgba(0,0,0,0.2)', padding: '1.5rem', borderRadius: '12px' }}>
                                        <div className="pills-container" style={{ justifyContent: 'flex-start', flexWrap: 'wrap', gap: '10px' }}>
                                            {evaluationResult.missing_keywords.length > 0 ? (
                                                evaluationResult.missing_keywords.map((skill, idx) => (
                                                    <span key={idx} className="glow-pill" style={{ background: 'rgba(0, 229, 255, 0.1)', color: '#67e8f9', borderColor: 'rgba(0, 229, 255, 0.3)', padding: '8px 16px', borderRadius: '20px' }}>
                                                        {skill}
                                                    </span>
                                                ))
                                            ) : (
                                                <span style={{ color: '#10b981' }}>Outstanding! No major keyword gaps found.</span>
                                            )}
                                        </div>
                                    </div>
                                </div>

                                {/* 4. Interview Danger Zones */}
                                {evaluationResult.interview_danger_zones && evaluationResult.interview_danger_zones.length > 0 && (
                                    <div className="panel glass-card-premium" style={{ marginBottom: '2rem' }}>
                                        <h2 className="panel-title" style={{ color: '#fb923c', display: 'flex', alignItems: 'center', gap: '8px' }}>
                                            <Crosshair size={22} /> Interview Danger Zones
                                        </h2>
                                        <p style={{ color: 'var(--text-secondary)', marginBottom: '15px' }}>The top 3 hardest questions the hiring manager will ask to challenge the gaps in your resume.</p>
                                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: '1rem' }}>
                                            {evaluationResult.interview_danger_zones.map((zone, idx) => (
                                                <div key={idx} style={{ background: 'rgba(0,0,0,0.3)', border: '1px solid rgba(251, 146, 60, 0.3)', borderRadius: '8px', padding: '1.2rem' }}>
                                                    <div style={{ color: '#fdba74', fontWeight: 'bold', marginBottom: '8px', fontSize: '1.05rem' }}>
                                                        Q{idx + 1}: "{zone.question}"
                                                    </div>
                                                    <div style={{ color: '#d6d3d1', fontSize: '0.9rem', borderLeft: '2px solid #fb923c', paddingLeft: '10px' }}>
                                                        <span style={{ color: '#fb923c', fontSize: '0.8rem', fontWeight: 'bold', display: 'block' }}>REASONING:</span>
                                                        {zone.reasoning}
                                                    </div>
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                {/* 🔥 NEW HIGH-VISIBILITY ROASTS SECTION 🔥 */}
                                <div className="panel glass-card-premium">
                                    <h2 className="panel-title" style={{ color: '#b620e0' }}>🔥 Constructive Roasts & Rewrites</h2>
                                    <p style={{ color: 'var(--text-secondary)', marginBottom: '20px' }}>Direct, brutal feedback on how a recruiter perceives your weak bullet points.</p>

                                    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>
                                        {evaluationResult.constructive_roasts.map((roast, idx) => (
                                            <div key={idx} style={{
                                                background: 'rgba(10, 10, 10, 0.6)',
                                                border: '1px solid rgba(182, 32, 224, 0.3)',
                                                borderRadius: '12px',
                                                overflow: 'hidden',
                                                boxShadow: '0 4px 15px rgba(0,0,0,0.2)'
                                            }}>
                                                {/* Section 1: The Garbage Bullet */}
                                                <div style={{ padding: '1.2rem', background: 'rgba(239, 68, 68, 0.08)', borderBottom: '1px solid rgba(255,255,255,0.05)' }}>
                                                    <span style={{ background: '#ef4444', color: '#fff', padding: '3px 8px', borderRadius: '4px', fontSize: '0.75rem', fontWeight: 'bold', letterSpacing: '1px', display: 'inline-block', marginBottom: '8px' }}>
                                                        WEAK BULLET
                                                    </span>
                                                    {/* Strikethrough to emphasize they need to delete this */}
                                                    <p style={{ color: '#fca5a5', margin: 0, fontSize: '1.05rem', textDecoration: 'line-through', opacity: 0.8 }}>
                                                        "{roast.weak_bullet}"
                                                    </p>
                                                </div>

                                                {/* Section 2: The Brutal Critique */}
                                                <div style={{ padding: '1.2rem', borderLeft: '4px solid #f59e0b', borderBottom: '1px solid rgba(255,255,255,0.05)' }}>
                                                    <span style={{ color: '#f59e0b', fontSize: '0.85rem', fontWeight: 'bold', letterSpacing: '1px', display: 'block', marginBottom: '6px' }}>
                                                        WHY IT SUCKS:
                                                    </span>
                                                    <p style={{ color: '#fcd34d', margin: 0, fontSize: '0.95rem', lineHeight: '1.5' }}>
                                                        {roast.critique}
                                                    </p>
                                                </div>

                                                {/* Section 3: The Fix */}
                                                <div style={{ padding: '1.2rem', background: 'rgba(16, 185, 129, 0.05)', borderLeft: '4px solid #10b981', position: 'relative' }}>
                                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                                                        <span style={{ color: '#10b981', fontSize: '0.85rem', fontWeight: 'bold', letterSpacing: '1px' }}>
                                                            AI REWRITE (USE THIS):
                                                        </span>
                                                        <button
                                                            onClick={() => handleCopyRewrite(roast.rewrite, idx)}
                                                            style={{
                                                                background: 'rgba(16, 185, 129, 0.2)',
                                                                border: '1px solid rgba(16, 185, 129, 0.5)',
                                                                color: '#10b981',
                                                                padding: '4px 10px',
                                                                borderRadius: '4px',
                                                                cursor: 'pointer',
                                                                fontSize: '0.8rem',
                                                                transition: 'all 0.2s'
                                                            }}
                                                        >
                                                            {copyState[idx] || '📋 Copy'}
                                                        </button>
                                                    </div>
                                                    <p style={{ color: '#a7f3d0', margin: 0, fontSize: '1.1rem', fontWeight: '500', lineHeight: '1.5' }}>
                                                        {roast.rewrite}
                                                    </p>
                                                </div>
                                            </div>
                                        ))}

                                        {evaluationResult.constructive_roasts.length === 0 && (
                                            <div style={{ color: '#10b981', padding: '1rem', background: 'rgba(16, 185, 129, 0.1)', borderRadius: '8px', textAlign: 'center' }}>
                                                ✅ Outstanding work. The AI could not find any weak bullet points to roast.
                                            </div>
                                        )}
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

export default AtsEvaluatorPage;
