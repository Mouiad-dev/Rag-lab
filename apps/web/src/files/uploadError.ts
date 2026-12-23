/** An upload the API refused; `code` is its error code, or null when there was no usable answer. */
export class UploadError extends Error {
  constructor(readonly code: string | null) {
    super("upload_failed");
  }
}

const REASONS = {
  unsupported_media_type: "files.upload.err.type",
  media_type_mismatch: "files.upload.err.mismatch",
  empty_upload: "files.upload.err.empty",
  upload_too_large: "files.upload.err.size",
  invalid_text_encoding: "files.upload.err.encoding",
  invalid_filename: "files.upload.err.name",
} as const;

/** The text key that explains a failed upload. */
export function uploadErrorKey(error: unknown) {
  const code = error instanceof UploadError ? error.code : null;
  return code !== null && Object.hasOwn(REASONS, code)
    ? REASONS[code as keyof typeof REASONS]
    : "error.upload";
}
