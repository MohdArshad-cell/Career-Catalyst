import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Check, Copy, LoaderCircle, MessageSquare, Plus, Sparkles } from 'lucide-react';

type Answer = { answer: string; fromResume: boolean };
export type ApplicationDraft = Answer & { question: string; originalQuestion: string };

type Props = {
    dirty: boolean;
    asking: boolean;
    onAsk: (question: string, previous?: ApplicationDraft) => Promise<Answer>;
};

const examples = [
    'Why are you interested in this role?',
    'What makes you a good fit?',
    'Describe a relevant project and its impact.',
];

export default function ApplicationQuestions({ dirty, asking, onAsk }: Props) {
    const [question, setQuestion] = useState('');
    const [draft, setDraft] = useState<ApplicationDraft>();
    const [history, setHistory] = useState<ApplicationDraft[]>([]);
    const [error, setError] = useState('');
    const [copied, setCopied] = useState(false);
    const input = useRef<HTMLTextAreaElement>(null);
    const output = useRef<HTMLTextAreaElement>(null);
    const submitting = useRef(false);

    const answeredQuestion = draft?.question;
    useEffect(() => {
        if (answeredQuestion && !asking) output.current?.scrollIntoView({ block: 'nearest' });
    }, [answeredQuestion, asking]);

    function startQuestion(value = '') {
        if (draft) setHistory(items => [...items, draft]);
        setDraft(undefined);
        setQuestion(value);
        setError('');
        setCopied(false);
        input.current?.focus();
    }

    async function submit(event: React.FormEvent) {
        event.preventDefault();
        const prompt = question.trim();
        if (!prompt || dirty || submitting.current) return;
        submitting.current = true;
        setError('');
        setCopied(false);
        try {
            const response = await onAsk(prompt, draft);
            if (draft) setHistory(items => [...items, draft]);
            setDraft({ question: prompt, originalQuestion: draft?.originalQuestion ?? prompt, ...response });
            setQuestion('');
        } catch (err) {
            const detail = axios.isAxiosError(err) && err.response?.data?.detail;
            setError(typeof detail === 'string' ? detail :
                'Could not get the answer. Check your connection and sign-in, then try again.');
        } finally {
            submitting.current = false;
        }
    }

    async function copyAnswer() {
        if (!draft) return;
        try {
            await navigator.clipboard.writeText(draft.answer);
            setCopied(true);
        } catch {
            output.current?.select();
            setError('Your browser blocked copying. Copy the selected answer manually.');
        }
    }

    return <section id="application-questions" className="tailor-panel glass-panel tailor-questions"
        aria-labelledby="application-questions-title">
        <div className="tailor-heading">
            <h2 id="application-questions-title"><MessageSquare size={20} /> Application questions</h2>
            {draft && <button type="button" className="btn-outline" onClick={() => startQuestion()}>
                <Plus size={16} /> New question
            </button>}
        </div>
        {history.length > 0 && <details>
            <summary>Earlier answers ({history.length})</summary>
            {history.map((item, index) => <article key={index}>
                <strong>{item.question}</strong>
                <p>{item.answer}</p>
            </article>)}
        </details>}
        {draft && <div className="tailor-answer">
            <strong>{draft.question}</strong>
            {draft.fromResume && <small role="status">
                Gemini was unavailable. This draft uses matching details from your resume. No credit was charged.
            </small>}
            <textarea ref={output} aria-label="Edit your answer" rows={6} maxLength={5000}
                value={draft.answer} onChange={event => {
                    setDraft({ ...draft, answer: event.target.value });
                    setCopied(false);
                }} />
            <div className="tailor-heading">
                <small>{draft.answer.match(/\S+/g)?.length ?? 0} words · {draft.answer.length} characters</small>
                <button type="button" className="btn-outline" disabled={!draft.answer.trim()} onClick={copyAnswer}>
                    {copied ? <><Check size={16} /> Copied</> : <><Copy size={16} /> Copy answer</>}
                </button>
            </div>
        </div>}
        <form onSubmit={submit}>
            <label htmlFor="application-prompt">{draft ? 'Ask a follow-up' : 'Paste a question from the application'}</label>
            {!draft && <div className="tailor-examples">
                {examples.map(example => <button key={example} type="button" className="btn-outline"
                    onClick={() => startQuestion(example)}>{example}</button>)}
            </div>}
            <textarea id="application-prompt" ref={input} rows={3} maxLength={2000}
                placeholder={draft ? 'Make this shorter and focus on my most relevant project…'
                    : 'Enter your question and any word or character limit…'}
                value={question} onChange={event => { setQuestion(event.target.value); setError(''); }} />
            {dirty && <small className="tailor-unsaved">Regenerate the PDF to use your latest edits.</small>}
            {error && <p role="alert">{error}</p>}
            <div className="tailor-question-actions">
                <small id="application-processing">Gemini uses your question, resume preview and job description
                    {draft ? ' plus the draft above' : ''}. Free-tier inputs may be used to improve Google products.</small>
                <button type="submit" className="btn-premium" aria-describedby="application-processing"
                    disabled={dirty || asking || !question.trim() || (!!draft && !draft.answer.trim())}>
                    {asking ? <span role="status"><LoaderCircle size={16} /> Drafting…</span>
                        : <><Sparkles size={16} /> {draft ? 'Ask follow-up' : 'Draft answer'} · 1 credit</>}
                </button>
            </div>
        </form>
    </section>;
}
