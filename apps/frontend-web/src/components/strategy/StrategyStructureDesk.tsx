import { useEffect, useRef, useState } from "react";
import type { PropsWithChildren } from "react";
import { fetchXauusdStructure, fetchXauusdStructureJob, replayXauusdStructure, retryXauusdStructure } from "@/adapters/xauusdStructure";
import type { XauusdStructureJob } from "@/adapters/xauusdStructure";
import type { XauusdStructureRead } from "@/types/xauusd-structure";
import { StrategyStructureDeskView } from "./StrategyStructureDeskView";

export { StrategyStructureDeskView } from "./StrategyStructureDeskView";

const READ_INTERVAL_MS = 15000;
const JOB_INTERVAL_MS = 2000;
const TERMINAL_JOB = new Set(["ok", "partial", "failed", "ignored", "completed"]);
const UNSUCCESSFUL_JOB = new Set(["failed", "partial", "ignored"]);

function finishedNotice(job: XauusdStructureJob): string {
  if (job.notice) return job.notice;
  const action = job.interpret ? "事件解读" : "已存 K 线重算";
  if (UNSUCCESSFUL_JOB.has(job.status)) {
    return `${action}未成功${job.error ? ` · ${job.error}` : ""}。`;
  }
  return job.interpret ? "解读任务已返回，请查看该事件的模型结果。" : "已重算已存 K 线，本次回执未提供新增数量。";
}

export function StrategyStructureDesk({ children }: PropsWithChildren = {}) {
  const [model, setModel] = useState<XauusdStructureRead | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const submitLock = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    void fetchXauusdStructure(controller?.signal)
      .then((next) => {
        if (!cancelled) {
          setModel(next);
          setReadError(null);
        }
      })
      .catch((cause: unknown) => {
        if (!cancelled && !(cause instanceof Error && cause.name === "AbortError")) {
          setReadError(cause instanceof Error ? cause.message : "看盘资料读取失败");
        }
      });
    return () => {
      cancelled = true;
      controller?.abort();
    };
  }, [reloadToken]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (typeof document === "undefined" || document.visibilityState === "visible") {
        setReloadToken((value) => value + 1);
      }
    }, READ_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!jobId) return undefined;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void fetchXauusdStructureJob(jobId)
        .then((job) => {
          if (cancelled || !TERMINAL_JOB.has(job.status)) return;
          submitLock.current = false;
          setPending(false);
          setJobId(null);
          setRetrying(null);
          setNotice(finishedNotice(job));
          setReloadToken((value) => value + 1);
        })
        .catch((cause: unknown) => {
          if (cancelled) return;
          submitLock.current = false;
          setPending(false);
          setJobId(null);
          setRetrying(null);
          setNotice(null);
          setActionError(cause instanceof Error ? cause.message : "任务读取失败");
        });
    }, JOB_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [jobId]);

  const busy = jobId !== null || pending;

  function submit(kind: "replay" | "retry", eventId?: string, evidenceHash?: string) {
    if (!model || submitLock.current || jobId || pending) return;
    submitLock.current = true;
    setPending(true);
    setNotice(null);
    setActionError(null);
    if (kind === "retry" && eventId) setRetrying(eventId);
    const request = kind === "replay"
      ? replayXauusdStructure(model.source_family)
      : retryXauusdStructure(eventId || "", model.source_family, evidenceHash);
    void request
      .then((job) => {
        if (!mountedRef.current) return;
        setJobId(job.job_id);
        setNotice(job.notice || (kind === "replay" ? "已提交重算已存 K 线。没有拉取实时价格。" : "已提交这一条已存证据版本的解读。"));
      })
      .catch((cause: unknown) => {
        if (!mountedRef.current) return;
        submitLock.current = false;
        setPending(false);
        setRetrying(null);
        setNotice(null);
        setActionError(cause instanceof Error ? cause.message : "补算提交失败");
      });
  }

  return (
    <StrategyStructureDeskView
      model={model}
      error={readError ?? actionError}
      readFailed={Boolean(readError)}
      notice={notice}
      retrying={retrying}
      busy={busy}
      onRefresh={() => {
        setActionError(null);
        setReloadToken((value) => value + 1);
      }}
      onReplay={() => submit("replay")}
      onRetry={(eventId, evidenceHash) => submit("retry", eventId, evidenceHash)}
    >{children}</StrategyStructureDeskView>
  );
}
