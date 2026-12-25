import { useCallback, useEffect, useRef, useState } from "react";
import { isApiError } from "../api/client";
import { isAbortError } from "../lib/errors";

export interface CursorPageResponse<TItem> {
  items: TItem[];
  pagination: {
    next_cursor: string | null;
    has_more: boolean;
  };
}

export interface UseCursorPaginationOptions<TItem> {
  fetchPage: (
    cursor: string | undefined,
    signal: AbortSignal,
  ) => Promise<CursorPageResponse<TItem>>;
  getItemKey: (item: TItem) => string | number;
  enabled?: boolean;
  fallbackErrorMessage: string;
  fallbackLoadMoreErrorMessage: string;
}

export interface UseCursorPaginationResult<TItem> {
  items: TItem[];
  setItems: React.Dispatch<React.SetStateAction<TItem[]>>;
  nextCursor: string | null;
  hasMore: boolean;
  loading: boolean;
  loadingMore: boolean;
  errorMessage: string | null;
  loadMoreError: string | null;
  loadMore: () => void;
  reload: () => void;
}

export function useCursorPagination<TItem>({
  fetchPage,
  getItemKey,
  enabled = true,
  fallbackErrorMessage,
  fallbackLoadMoreErrorMessage,
}: UseCursorPaginationOptions<TItem>): UseCursorPaginationResult<TItem> {
  const [items, setItems] = useState<TItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(enabled);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const listAbortRef = useRef<AbortController | null>(null);
  const moreAbortRef = useRef<AbortController | null>(null);
  const getItemKeyRef = useRef(getItemKey);

  useEffect(() => {
    getItemKeyRef.current = getItemKey;
  }, [getItemKey]);

  useEffect(() => {
    listAbortRef.current?.abort();
    moreAbortRef.current?.abort();
    setLoadingMore(false);
    setLoadMoreError(null);

    if (!enabled) {
      setLoading(false);
      setErrorMessage(null);
      return;
    }

    const controller = new AbortController();
    listAbortRef.current = controller;

    setLoading(true);
    setErrorMessage(null);

    void fetchPage(undefined, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setItems(response.items);
        setNextCursor(response.pagination.next_cursor);
        setHasMore(response.pagination.has_more);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setErrorMessage(
          isApiError(error) ? error.message : fallbackErrorMessage,
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
      moreAbortRef.current?.abort();
    };
  }, [enabled, fetchPage, fallbackErrorMessage, reloadToken]);

  const loadMore = useCallback(() => {
    if (!enabled || !hasMore || !nextCursor || loadingMore) {
      return;
    }
    moreAbortRef.current?.abort();
    const controller = new AbortController();
    moreAbortRef.current = controller;

    setLoadingMore(true);
    setLoadMoreError(null);

    void fetchPage(nextCursor, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setItems((prev) => {
          const seen = new Set(prev.map((item) => getItemKeyRef.current(item)));
          const merged = [...prev];
          for (const item of response.items) {
            if (!seen.has(getItemKeyRef.current(item))) {
              merged.push(item);
            }
          }
          return merged;
        });
        setNextCursor(response.pagination.next_cursor);
        setHasMore(response.pagination.has_more);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setLoadMoreError(
          isApiError(error) ? error.message : fallbackLoadMoreErrorMessage,
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingMore(false);
        }
      });
  }, [
    enabled,
    fetchPage,
    fallbackLoadMoreErrorMessage,
    hasMore,
    loadingMore,
    nextCursor,
  ]);

  const reload = useCallback(() => {
    setReloadToken((n) => n + 1);
  }, []);

  return {
    items,
    setItems,
    nextCursor,
    hasMore,
    loading,
    loadingMore,
    errorMessage,
    loadMoreError,
    loadMore,
    reload,
  };
}
