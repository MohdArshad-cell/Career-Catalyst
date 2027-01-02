type Preview = {
    job_id: string;
    resume_id?: string;
    profile_version?: number;
    pdf_base64: string;
};

// The server checks the job against the original source. Only edited previews
// need a PDF import, and that content stays separate from the original.
export function matchingSource(result: Preview, original: string, edited: boolean) {
    return {
        tailor_job_id: result.job_id,
        resume_id: result.resume_id,
        profile_version: result.profile_version,
        resume_text: result.resume_id ? '' : original,
        previewPdf: edited ? result.pdf_base64 : undefined,
    };
}
