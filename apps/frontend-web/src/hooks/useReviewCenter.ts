import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchReviewCenterReviews, resolveReviewCenterReview, type ReviewActionKind } from "@/adapters/agentTasks";
import type { TaskReviewViewModel } from "@/types/agent-task";

interface ReviewCenterState {
  reviews: TaskReviewViewModel[];
  total: number;
  countsByStatus: Record<string, number> | null;
  source: "api" | "unavailable";
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  actionReviewId: string | null;
  actionError: Error | null;
  rerunReceipt: string | null;
  resolveReview: (review: TaskReviewViewModel, action: ReviewActionKind) => Promise<void>;
  refetch: () => void;
}

export function useReviewCenter(params: { status?: string; sourceModule?: string; runId?: string }): ReviewCenterState {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["review-center", params],
    queryFn: ({ signal }) => fetchReviewCenterReviews(params, signal),
    retry: false,
  });
  const result = query.isError ? undefined : query.data;
  const [actionReviewId, setActionReviewId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<Error | null>(null);
  const [rerunReceipt, setRerunReceipt] = useState<string | null>(null);

  return {
    reviews: result?.reviews ?? [],
    total: result?.total ?? 0,
    countsByStatus: result?.countsByStatus ?? null,
    source: result?.source ?? "unavailable",
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    actionReviewId,
    rerunReceipt,
    actionError,
    resolveReview: async (review, action) => {
      setActionReviewId(review.review_id);
      setActionError(null);
      setRerunReceipt(null);
      try {
        const receipt = await resolveReviewCenterReview(review.review_id, action, {
          actor: "review_center",
          reason: action === "use-fallback" ? "采用 AgentLoop 备用输出" : action,
          expectedStatus: review.status,
        });
        if (action === "rerun") {
          const message = receipt.execution_mode === "recorded_only" && receipt.message_zh
            ? receipt.message_zh
            : "服务端未返回登记回执，请核对复核记录。";
          setRerunReceipt(`${review.review_id} · ${message}`);
        }
        await client.invalidateQueries({ queryKey: ["review-center"] });
      } catch (cause) {
        setActionError(cause instanceof Error ? cause : new Error("复核动作执行失败"));
      } finally {
        setActionReviewId(null);
      }
    },
    refetch: () => { void query.refetch(); },
  };
}
