import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import axios from 'axios';
import AiTailorPage from './AiTailorPage';

jest.mock('axios', () => ({ get: jest.fn(), post: jest.fn() }));
jest.mock('../supabaseClient', () => ({
    supabase: { auth: { getSession: async () => ({ data: { session: { access_token: 'test' } } }) } }
}));

const post = axios.post as jest.Mock;
const submit = () => screen.getByRole('button', { name: 'Tailor My Resume' });
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });

beforeEach(() => {
    URL.createObjectURL = jest.fn(() => 'blob:test');
    URL.revokeObjectURL = jest.fn();
    Object.defineProperty(window, 'crypto', { value: { randomUUID: () => 'test-key' }, configurable: true });
    (axios.get as jest.Mock).mockResolvedValue({ data: { resumes: [{ id: 'saved', resume_name: 'Vault CV' }] } });
    post.mockReset().mockResolvedValue({ data: { job_id: 'job', pdf_base64: 'QQ==', latex_code: 'Preview' } });
});

test('requires consent and compiles manual edits locally', async () => {
    render(<AiTailorPage />);
    await screen.findByText('Vault CV');
    change('Resume text', 'Sample');
    change('Job description', 'Analyst');
    expect(submit()).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(submit());
    await screen.findByText('Download PDF');
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][1]).toMatchObject({ resume_text: 'Sample', processing_consent: true });
    change('Edit LaTeX', 'Edited');
    expect(screen.getByText('Download PDF')).toBeDisabled();
    fireEvent.click(screen.getByText('Regenerate PDF'));
    await waitFor(() => expect(screen.getByText('Download PDF')).toBeEnabled());
    expect(post.mock.calls[1][0]).toMatch(/compile-only$/);
});

test('vault selection sends an id, template changes only replay the verified job', async () => {
    render(<AiTailorPage />);
    await screen.findByText('Vault CV');
    change('Resume Vault', 'saved');
    change('Job description', 'Analyst');
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(submit());
    await screen.findByText('Download PDF');
    expect(post.mock.calls[0][1].resume_id).toBe('saved');
    expect(post.mock.calls[0][1].resume_text).toBeUndefined();
    change('Template', 'classic');
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][1]).toMatchObject({ job_id: 'job', template_name: 'classic', review_only: true });
});

test('editor precedes the preview and downloads stay above the resume', async () => {
    render(<AiTailorPage />);
    await screen.findByText('Vault CV');
    change('Resume text', 'Software engineer');
    change('Job description', 'Engineer');
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(submit());
    const editor = await screen.findByRole('region', { name: 'LaTeX editor' });
    const preview = screen.getByRole('region', { name: 'Resume preview' });
    expect(editor.compareDocumentPosition(preview)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const downloads = within(preview).getByRole('group', { name: 'Download resume' });
    const pdf = await within(preview).findByTitle('Resume PDF');
    expect(downloads.compareDocumentPosition(pdf)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(within(downloads).getAllByRole('button')).toHaveLength(3);
    change('Edit LaTeX', 'Updated');
    expect(within(editor).getByText('Preview needs updating')).toBeInTheDocument();
    expect(within(downloads).getByText('Download LaTeX')).toBeEnabled();
    expect(within(downloads).getByText('Download DOCX')).toBeDisabled();
    expect(within(downloads).getByText('Download PDF')).toBeDisabled();
});

test('upload accepts reviewable text and Gemini failures surface without a preview', async () => {
    post.mockResolvedValueOnce({ data: { source: 'Unusual format', warnings: ['Check OCR'] } })
        .mockRejectedValueOnce({ response: { data: { detail: 'Gemini is unavailable' } } });
    render(<AiTailorPage />);
    fireEvent.change(screen.getByLabelText(/Upload resume/), { target: { files: [new File(['text'], 'cv.pdf')] } });
    await screen.findByDisplayValue('Unusual format');
    change('Job description', 'Analyst');
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(submit());
    expect(await screen.findByRole('alert')).toHaveTextContent('Gemini is unavailable');
    expect(screen.queryByText('Download PDF')).toBeNull();
    expect(submit()).toBeEnabled();
});
