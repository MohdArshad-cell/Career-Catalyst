import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import axios from 'axios';
import AiTailorPage from './AiTailorPage';

jest.mock('axios', () => ({ get: jest.fn(), post: jest.fn() }));
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }), { virtual: true });
jest.mock('../supabaseClient', () => ({
    supabase: { auth: { getSession: async () => ({ data: { session: { user: {}, access_token: 'test' } } }) } }
}));
jest.mock('../components/Toast', () => ({ useToast: () => ({ showToast: jest.fn() }) }));

test('empty report shows no score after submission, manual edit, or resubmission', async () => {
    URL.createObjectURL = jest.fn(() => 'blob:test');
    URL.revokeObjectURL = jest.fn();
    (axios.get as jest.Mock).mockResolvedValue({ data: { resumes: [] } });
    (axios.post as jest.Mock).mockImplementation(async () => ({ data: {
        latex_code: 'Synthetic resume', pdf_base64: 'QQ==', report: {}
    } }));
    render(<AiTailorPage />);
    fireEvent.change(screen.getByPlaceholderText(/Paste your resume text/), { target: { value: 'Example' } });
    fireEvent.change(screen.getByPlaceholderText(/Paste the target JD/), { target: { value: 'C++ required' } });
    await waitFor(() => expect(screen.getByRole("button", { name: /Tailor My Resume/ })).toBeEnabled());
    for (let submission = 0; submission < 2; submission++) {
        fireEvent.click(screen.getByRole('button', { name: /Tailor My Resume/ }));
        const editor = await screen.findByDisplayValue('Synthetic resume');
        expect(screen.queryByText(/\d+%|Keywords Injected|Estimated ATS Match/i)).toBeNull();
        fireEvent.change(editor, { target: { value: 'Manually edited' } });
        expect(screen.queryByText(/\d+%|Keywords Injected|Estimated ATS Match/i)).toBeNull();
    }
});


test('v2 sends the selected resume ID and renders the local evidence report', async () => {
    (axios.get as jest.Mock).mockImplementation(async (url: string) => ({
        data: url.endsWith('/capabilities') ? { v2_enabled: true } : { resumes: [
            { id: 'saved-id', resume_name: 'My resume', resume_text: 'private resume text' },
        ] },
    }));
    const post = axios.post as jest.Mock;
    post.mockClear();
    post.mockResolvedValueOnce({ data: {
        mode: 'local', warnings: [], changes: [], profile_version: 2,
        report: { required_total: 1, supported_by_profile: 1, requirements: [{
            requirement: { id: 'req.0', term: 'C++', priority: 'required', excerpt: 'C++ required' },
            status: 'explicit', source_id: 'fact.0', phrase: 'C++',
        }] },
    } });
    render(<AiTailorPage />);
    await screen.findByText('My resume');
    fireEvent.change(screen.getByPlaceholderText(/Paste the target JD/), { target: { value: 'C++ required' } });
    fireEvent.click(screen.getByRole('button', { name: /Tailor My Resume/ }));
    expect(await screen.findByText('1 of 1 required qualifications supported by the profile')).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(1);
    const payload = post.mock.calls[0][1];
    expect(payload).toMatchObject({ resume_id: 'saved-id', local_only: true });
    expect(payload).not.toHaveProperty('resume_text');
    expect(payload).not.toHaveProperty('ai_model');
});

test('V2 forwards the selected layout and surfaces scoped duration and restored edits', async () => {
    (axios.get as jest.Mock).mockImplementation(async (url: string) => ({
        data: url.endsWith('/capabilities') ? { v2_enabled: true } : { resumes: [] },
    }));
    const post = axios.post as jest.Mock;
    post.mockClear();
    post.mockResolvedValueOnce({ data: {
        mode: 'local', warnings: [], changes: [], restored: { first: 'Review required. Original retained.' },
        report: { required_total: 1, supported_by_profile: 0, requirements: [{
            requirement: { id: 'req.0', term: 'Java', priority: 'required', excerpt: '3 years of Java' },
            status: 'uncertain', verified_months: 12,
        }] },
    } });
    render(<AiTailorPage />);
    const layout = await screen.findByRole('combobox', { name: /Layout/ });
    fireEvent.change(layout, { target: { value: 'extended_cv' } });
    fireEvent.change(screen.getByPlaceholderText(/Paste your resume text/), { target: { value: 'Example User' } });
    fireEvent.change(screen.getByPlaceholderText(/Paste the target JD/), { target: { value: '3 years of Java' } });
    fireEvent.click(screen.getByRole('button', { name: /Tailor My Resume/ }));
    expect(await screen.findByText('12 verified months in scope')).toBeInTheDocument();
    expect(screen.getByText(/Original retained/)).toBeInTheDocument();
    expect(post.mock.calls[0][1]).toMatchObject({ layout_mode: 'extended_cv', local_only: true });
    fireEvent.change(layout, { target: { value: 'one_page' } });
    expect(screen.queryByText(/Original retained/)).toBeNull();
});

test('a timed out tailoring request stops the spinner without automatically resubmitting', async () => {
    (axios.get as jest.Mock).mockResolvedValue({ data: { resumes: [], v2_enabled: false } });
    const post = axios.post as jest.Mock;
    post.mockClear();
    post.mockRejectedValueOnce({ code: 'ECONNABORTED' });
    render(<AiTailorPage />);
    fireEvent.change(screen.getByPlaceholderText(/Paste your resume text/), { target: { value: 'Sample' } });
    fireEvent.change(screen.getByPlaceholderText(/Paste the target JD/), { target: { value: 'Java' } });
    const button = screen.getByRole('button', { name: /Tailor My Resume/ });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Check History');
    expect(button).toBeEnabled();
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][2].timeout).toBe(60000);
});
