import React, {useEffect, useState} from 'react';
import axios from 'axios';
import {supabase} from '../supabaseClient';

const api = process.env.REACT_APP_API_BASE_URL || 'http://localhost:8000';

export interface SavedResume {
    id: string;
    resume_name: string;
    resume_text: string;
    tailor_source_version?: number;
}

export function useResumeVault() {
    const [resumes, setResumes] = useState<SavedResume[]>([]);
    const [state, setState] = useState<'loading' | 'retrying' | 'ready' | 'failed' | 'signedOut'>('loading');
    const [revision, setRevision] = useState(0);

    useEffect(() => {
        const controller = new AbortController();
        const {signal} = controller;
        let timer: number | undefined;

        async function load(retry = false) {
            try {
                const {data: {session}, error} = await supabase.auth.getSession();
                if (signal.aborted) return;
                if (error) throw error;
                if (!session) {
                    setState('signedOut');
                    return;
                }
                const {data} = await axios.get(api + '/api/profile/resume', {
                    headers: {Authorization: 'Bearer ' + session.access_token},
                    signal, timeout: retry ? 45000 : 25000
                });
                if (signal.aborted) return;
                // A startup page can return HTTP 200 before the API is ready.
                if (!Array.isArray(data?.resumes)) throw new Error('Unexpected Vault response');
                setResumes(data.resumes);
                setState('ready');
            } catch (error) {
                if (signal.aborted) return;
                const code = axios.isAxiosError(error) ? error.response?.status : undefined;
                if (code === 401 || code === 403) {
                    setState('signedOut');
                } else if (!retry && (!code || [502, 503, 504].includes(code))) {
                    setState('retrying');
                    timer = window.setTimeout(() => load(true), 2000);
                } else {
                    setState('failed');
                }
            }
        }

        setState('loading');
        load();
        return () => {
            controller.abort();
            window.clearTimeout(timer);
        };
    }, [revision]);

    function reload() {
        setRevision(n => n + 1);
    }

    const status = state === 'ready' ? null :
        state === 'failed' || state === 'signedOut' ? (
            <div role="alert">
                {state === 'signedOut' ? 'Sign in again to access your Resume Vault.' : 'Could not load your Resume Vault.'}
                {' '}<button type="button" className="btn-outline" onClick={reload}>Retry</button>
            </div>
        ) : (
            <p role="status">{state === 'retrying' ? 'Reconnecting to your Resume Vault…' : 'Loading saved resumes…'}</p>
        );
    return {resumes, status, reload};
}
