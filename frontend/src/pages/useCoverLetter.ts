import {useRef, useState} from 'react';
import axios from 'axios';
import {supabase} from '../supabaseClient';
import {retryWhen} from './reviewContext';
import type {Letter} from './LetterWorkspace';

const api = process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000';

export interface JobContext {
    role?: string;
    company?: string;
    workplace_type?: string;
    employment_type?: string;
    location?: string;
    experience?: string;
    seniority?: string;
}

interface Inputs {
    jobContext?: JobContext;
    resume_text?: string;
    previewPdf?: string;
    tailor_job_id?: string;
    resume_id?: string;
    profile_version?: number;
    edited_resume_text?: string;
    job_description: string;
    source_revision?: string;
    editor?: boolean;
    role?: string;
    company?: string;
    recipient?: string;
}

export function useCoverLetter() {
    const [letter, setLetter] = useState<Letter>();
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);
    const [dirty, setDirty] = useState(false);
    const [revision, setRevision] = useState(0);
    const pending = useRef(false);

    function reset() {
        setLetter(undefined);
        setDirty(false);
        setError('');
    }

    async function generate(inputs: Inputs, sample = false) {
        if (pending.current || (dirty && !window.confirm('Replace your unsaved letter edits if a new draft is returned?'))) return;
        pending.current = true;
        setLoading(true);
        setError('');
        try {
            const {data: {session}} = await supabase.auth.getSession();
            if (!session) {
                setError('Sign in again to create a cover letter.');
                return;
            }
            const headers = {Authorization: 'Bearer ' + session.access_token};
            const {previewPdf, jobContext, ...payload} = inputs;
            // Carry the exact vacancy identity alongside the full JD. The backend
            // extracts the remaining sections locally, including on older previews.
            if (jobContext) {
                payload.role = payload.role?.trim() || jobContext.role;
                payload.company = payload.company?.trim() || jobContext.company;
            }
            // A recompiled preview can contain both user edits and earlier AI wording.
            if (!sample && payload.tailor_job_id && previewPdf) {
                const form = new FormData();
                const bytes = Uint8Array.from(atob(previewPdf), c => c.charCodeAt(0));
                form.append('file', new Blob([bytes], {type: 'application/pdf'}), 'resume.pdf');
                const {data} = await axios.post(api + '/api/tailor/import', form, {headers, timeout: 35000});
                payload.edited_resume_text = typeof data.source === 'string' ? data.source : JSON.stringify(data.source);
            }
            if (!sample && (!(payload.resume_id || payload.resume_text?.trim()) || !payload.job_description.trim())) {
                setError('Provide a readable resume and the job description.');
                return;
            }
            const {data} = await axios.post<{cover_letter: Letter}>(
                api + '/api/ai/coverletter' + (sample ? '/sample' : ''), sample ? {} : payload,
                {headers: {...headers, 'Idempotency-Key': crypto.randomUUID()}, timeout: 85000}
            );
            if (!data.cover_letter?.text || !data.cover_letter.header) {
                setError('The letter was incomplete. Please reopen it with the same inputs.');
                return;
            }
            setLetter(data.cover_letter);
            setDirty(false);
            setRevision(v => v + 1);
        } catch (err) {
            const response = axios.isAxiosError(err) ? err.response : undefined;
            const detail = response?.data?.detail;
            if (response?.status === 401 || response?.status === 403) {
                setError('Sign in again to create a cover letter.');
            } else if (response?.status === 429) {
                const delay = Number(response.headers?.['retry-after']);
                setError((typeof detail === 'string' ? detail : 'Requests are temporarily limited.')
                    + retryWhen(delay ? Date.now() / 1000 + delay : undefined));
            } else {
                setError(typeof detail === 'string' ? detail : 'Could not retrieve your letter. Retry with the same inputs.');
            }
        } finally {
            pending.current = false;
            setLoading(false);
        }
    }

    return {letter, loading, error, setError, dirty, setDirty, revision, generate, reset};
}
