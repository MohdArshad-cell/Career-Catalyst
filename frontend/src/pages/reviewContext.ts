import { supabase } from '../supabaseClient';

interface Transfer {
    owner: string;
    resume: string;
    job: string;
    pages?: number;
    comparisonTicket?: string;
    target: string;
    until: number;
}

// Never persist a resume in history, a query string or browser storage.
let transfer: Transfer | undefined;
let expiry: ReturnType<typeof setTimeout> | undefined;

function clear() {
    transfer = undefined;
    if (expiry) clearTimeout(expiry);
}

supabase.auth.onAuthStateChange((event, session) => {
    if (event === 'SIGNED_OUT' || (transfer && session?.user.id !== transfer.owner)) clear();
});

export function sendReview(owner: string, target: string, resume: string, job: string, pages?: number, comparisonTicket?: string) {
    clear();
    transfer = {owner, target, resume, job, pages, comparisonTicket, until: Date.now() + 120000};
    expiry = setTimeout(clear, 120000);
}

export function takeReview(owner: string, target: string) {
    const pending = transfer;
    if (pending && pending.owner === owner && pending.target === target && pending.until > Date.now()) {
        clear();
        return pending;
    }
}

export function retryWhen(seconds?: number) {
    return seconds ? ' Try again after ' + new Date(seconds * 1000).toLocaleString(undefined, {
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
    }) + '.' : '';
}
