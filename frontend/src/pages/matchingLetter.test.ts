import {matchingSource} from './matchingLetter';

const preview = {job_id: 'job', pdf_base64: 'current', letter_source: 'AI draft'};

test('matching an upload never substitutes the generated document for the original', () => {
    expect(matchingSource(preview, 'Original', false)).toEqual({tailor_job_id: 'job', resume_text: 'Original'});
});

test('Vault uses only the preview revision, even with stale text in the upload control', () => {
    const saved = {...preview, resume_id: 'saved', profile_version: 7};
    expect(matchingSource(saved, 'Other candidate', false)).toEqual({
        tailor_job_id: 'job', resume_id: 'saved', profile_version: 7, resume_text: '',
    });
});

test('user changes are sent separately from the original upload', () => {
    expect(matchingSource(preview, 'Original', true)).toEqual({
        tailor_job_id: 'job', resume_text: 'Original', previewPdf: 'current',
    });
});
