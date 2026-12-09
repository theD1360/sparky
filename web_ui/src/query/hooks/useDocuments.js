import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchDocuments,
  fetchDocument,
  uploadDocument,
  deleteDocument,
  searchDocuments,
  fetchDocumentCollections,
  createDocumentCollection,
  renameDocumentCollection,
  deleteDocumentCollection,
  moveDocument,
  reviewDocument,
  keepDocument,
} from '../../services/api';
import { useAuth } from '../../components/auth/AuthProvider';
import { qk } from '../keys';

const EMPTY = [];

const useUserId = () => {
  const { user, token } = useAuth();
  const userId = (user && user.id) || null;
  return { userId, enabledBase: Boolean(userId && token) };
};

/** The user's uploaded documents (a bare array from the server). */
export function useDocuments() {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.documents(userId),
    enabled: enabledBase,
    queryFn: fetchDocuments,
  });
  return { ...query, documents: Array.isArray(query.data) ? query.data : EMPTY };
}

/** One document with its passages. The error carries `status` (a 404 is not retried by the shared query client). */
export function useDocument(id) {
  const { userId, enabledBase } = useUserId();
  return useQuery({
    queryKey: qk.document(userId, id),
    enabled: enabledBase && Boolean(id),
    queryFn: () => fetchDocument(id),
  });
}

/** mutateAsync({ file, collectionId }) resolves with { id, filename, status, chunks, collection_id }. */
export function useUploadDocument() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, collectionId }) => uploadDocument(file, collectionId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: qk.documents(userId) }),
  });
}

/** mutateAsync({ id }): the row disappears at once; a failed delete refetches it back. */
export function useDeleteDocument() {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  const key = qk.documents(userId);
  return useMutation({
    mutationFn: ({ id }) => deleteDocument(id),
    onMutate: async ({ id }) => {
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData(key, (data) => (Array.isArray(data) ? data.filter((d) => d.id !== id) : data));
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

/** Passage search. Idle until a query has been submitted; each distinct (q, mode, k) is one embedding call, so it is cached. */
export function useDocumentSearch(q, { mode = 'hybrid', k = 10, collectionId, includeGenerated = false } = {}) {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({
    queryKey: qk.documentSearch(userId, q, mode, k, collectionId, includeGenerated),
    enabled: enabledBase && Boolean(q),
    queryFn: () => searchDocuments(q, { mode, k, collectionId, includeGenerated }),
    retry: false,
    staleTime: 60 * 1000,
  });
  return { ...query, hits: Array.isArray(query.data) ? query.data : EMPTY };
}

/** The user's collections (Unsorted is not one of them). */
export function useCollections() {
  const { userId, enabledBase } = useUserId();
  const query = useQuery({ queryKey: qk.documentCollections(userId), enabled: enabledBase, queryFn: fetchDocumentCollections });
  return { ...query, collections: Array.isArray(query.data) ? query.data : EMPTY };
}

// Everything document-related lives under qk.documents(userId), so one invalidation refreshes the list,
// the collections (with their counts) and any cached search.
const useInvalidateDocuments = () => {
  const { userId } = useUserId();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: qk.documents(userId) });
};

/** mutateAsync(name) or mutateAsync({ name, teamId }) for a team's collection. A duplicate or reserved name rejects with `detail` (409). */
export function useCreateCollection() {
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: (arg) => (typeof arg === 'string' ? createDocumentCollection(arg) : createDocumentCollection(arg.name, arg.teamId)),
    onSettled: invalidate,
  });
}

/** mutateAsync({ id, name }). */
export function useRenameCollection() {
  const invalidate = useInvalidateDocuments();
  return useMutation({ mutationFn: ({ id, name }) => renameDocumentCollection(id, name), onSettled: invalidate });
}

/** mutateAsync({ id }): its documents become Unsorted. */
export function useDeleteCollection() {
  const invalidate = useInvalidateDocuments();
  return useMutation({ mutationFn: ({ id }) => deleteDocumentCollection(id), onSettled: invalidate });
}

/** mutateAsync({ id, collectionId }) (collectionId null = Unsorted). */
export function useMoveDocument() {
  const invalidate = useInvalidateDocuments();
  return useMutation({ mutationFn: ({ id, collectionId }) => moveDocument(id, collectionId), onSettled: invalidate });
}

/** mutateAsync({ id, reviewed }). */
export function useReviewDocument() {
  const invalidate = useInvalidateDocuments();
  return useMutation({ mutationFn: ({ id, reviewed }) => reviewDocument(id, reviewed), onSettled: invalidate });
}

/** mutateAsync({ id, kept, collectionId }): collectionId undefined does not move the document. */
export function useKeepDocument() {
  const invalidate = useInvalidateDocuments();
  return useMutation({ mutationFn: ({ id, kept, collectionId }) => keepDocument(id, kept, collectionId), onSettled: invalidate });
}
