// Dev stand-in until real auth: the default is LOCAL_DEV_SCOPE.project_id from
// packages/domain/src/rag_foundry_domain/documents.py. Override with VITE_PROJECT_ID.
export const PROJECT_ID: string =
  import.meta.env.VITE_PROJECT_ID ?? "2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f";
