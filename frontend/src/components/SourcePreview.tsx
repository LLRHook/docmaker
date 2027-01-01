import { lazy, memo, Suspense, useState, useCallback } from "react";
import type { SourceSnippet } from "../types/graph";
import { usePyloid } from "../hooks/usePyloid";

const HighlightedSnippet = lazy(() => import("./HighlightedSnippet"));

interface SourcePreviewProps {
  filePath: string;
  startLine: number;
  endLine: number;
  label?: string;
}

export const SourcePreview = memo(function SourcePreview({
  filePath,
  startLine,
  endLine,
  label,
}: SourcePreviewProps) {
  const [snippet, setSnippet] = useState<SourceSnippet | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const { getSourceSnippet } = usePyloid();

  const fetchSnippet = useCallback(async () => {
    if (snippet || loading) return;
    setLoading(true);
    try {
      const result = await getSourceSnippet(filePath, startLine, endLine);
      if (!result.error) {
        setSnippet(result);
      }
    } finally {
      setLoading(false);
    }
  }, [filePath, startLine, endLine, getSourceSnippet, snippet, loading]);

  const handleToggle = useCallback(() => {
    const next = !isOpen;
    setIsOpen(next);
    if (next && !snippet && !loading) {
      fetchSnippet();
    }
  }, [isOpen, snippet, loading, fetchSnippet]);

  const lineCount = endLine - startLine + 1;

  return (
    <div className="mt-1">
      <button
        onClick={handleToggle}
        className="flex items-center gap-1 text-xs text-gray-500 hover:text-gray-300 transition-colors"
      >
        <svg
          className={`w-3 h-3 transition-transform ${isOpen ? "rotate-90" : ""}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
        <svg className="w-3 h-3" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4" />
        </svg>
        {label || "Source"}
        <span className="text-gray-600">
          L{startLine}{lineCount > 1 ? `\u2013${endLine}` : ""}
        </span>
      </button>

      {isOpen && (
        <div className="mt-1 rounded border border-gray-700 overflow-hidden">
          {loading ? (
            <div className="flex items-center justify-center py-3 bg-gray-900">
              <div className="w-4 h-4 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
            </div>
          ) : snippet ? (
            <Suspense fallback={<pre className="overflow-x-auto text-xs">{snippet.source}</pre>}>
              <HighlightedSnippet snippet={snippet} filePath={filePath} />
            </Suspense>
          ) : null}
        </div>
      )}
    </div>
  );
});
