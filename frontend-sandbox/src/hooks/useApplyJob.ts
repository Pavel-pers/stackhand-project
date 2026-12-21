import { useCallback, useEffect, useRef, useState } from "react";
import {
  SandboxApiError,
  applyState,
  restoreStandI,
  subscribeJobEvents,
} from "../api/client";
import type {
  ApplyJobState,
  ApplyStepEvent,
  ConnectionMode,
  SandboxDesiredState,
} from "../api/types";
import type { ApplyPanelError } from "../components/ApplyProgressPanel";
import { validateServerLocal } from "../utils/sandbox";

function mergeSteps(
  existing: ApplyStepEvent[],
  incoming: ApplyStepEvent,
): ApplyStepEvent[] {
  if (existing.some((ev) => ev.seq === incoming.seq)) {
    return existing;
  }
  return [...existing, incoming].sort((a, b) => a.seq - b.seq);
}

export interface JobAttachOptions {
  syncDraftToAppliedOnComplete?: boolean;
}

export interface UseApplyJobOptions {
  initialActiveJob: ApplyJobState | null;
  onJobCompleted: (finalJob: ApplyJobState, options: JobAttachOptions) => void;
  onRefreshStatus: () => void;
}

export function useApplyJob(options: UseApplyJobOptions) {
  const [activeJob, setActiveJob] = useState<ApplyJobState | null>(null);
  const [jobSteps, setJobSteps] = useState<ApplyStepEvent[]>([]);
  const [applyError, setApplyError] = useState<ApplyPanelError | null>(null);
  const [usingPollingFallback, setUsingPollingFallback] = useState(false);
  const [submittingApply, setSubmittingApply] = useState(false);

  const [restoreDialogOpen, setRestoreDialogOpen] = useState(false);
  const [submittingRestore, setSubmittingRestore] = useState(false);

  const unsubscribeRef = useRef<(() => void) | null>(null);
  const attachedInitialJobIdRef = useRef<string | null>(null);
  const callbacksRef = useRef({
    onJobCompleted: options.onJobCompleted,
    onRefreshStatus: options.onRefreshStatus,
  });
  callbacksRef.current = {
    onJobCompleted: options.onJobCompleted,
    onRefreshStatus: options.onRefreshStatus,
  };

  const stopJobSubscription = useCallback(() => {
    if (unsubscribeRef.current !== null) {
      unsubscribeRef.current();
      unsubscribeRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      stopJobSubscription();
    };
  }, [stopJobSubscription]);

  const attachToJob = useCallback(
    (job: ApplyJobState, attachOptions: JobAttachOptions = {}) => {
      stopJobSubscription();
      setActiveJob(job);
      setJobSteps(job.steps ?? []);
      setUsingPollingFallback(false);

      if (job.status === "completed" || job.status === "failed") {
        return;
      }

      unsubscribeRef.current = subscribeJobEvents(job.job_id, {
        onStep: (ev) => {
          setJobSteps((prev) => mergeSteps(prev, ev));
        },
        onJobSnapshot: (snapshot) => {
          setActiveJob(snapshot);
          if (snapshot.steps.length > 0) {
            setJobSteps(snapshot.steps);
          }
        },
        onFallbackPolling: () => {
          setUsingPollingFallback(true);
        },
        onComplete: (finalJob) => {
          setActiveJob(finalJob);
          if (finalJob.steps.length > 0) {
            setJobSteps(finalJob.steps);
          }
          unsubscribeRef.current = null;
          if (finalJob.status === "completed") {
            callbacksRef.current.onJobCompleted(finalJob, attachOptions);
          }
          callbacksRef.current.onRefreshStatus();
        },
        onError: (err) => {
          setApplyError({
            code: "job_stream_error",
            message: err.message,
            issues: [],
          });
        },
      });
    },
    [stopJobSubscription],
  );

  useEffect(() => {
    const initialJob = options.initialActiveJob;
    if (
      initialJob &&
      attachedInitialJobIdRef.current !== initialJob.job_id
    ) {
      attachedInitialJobIdRef.current = initialJob.job_id;
      attachToJob(initialJob);
    }
  }, [options.initialActiveJob, attachToJob]);

  const isJobRunning =
    submittingApply ||
    submittingRestore ||
    activeJob?.status === "running" ||
    activeJob?.status === "pending";

  const handleConfirmRestoreStandI = useCallback(
    async (connectionMode: ConnectionMode) => {
      if (isJobRunning) {
        return;
      }
      setSubmittingRestore(true);
      setApplyError(null);
      try {
        const startedJob = await restoreStandI(connectionMode);
        setRestoreDialogOpen(false);
        attachToJob(startedJob, { syncDraftToAppliedOnComplete: true });
      } catch (err) {
        setRestoreDialogOpen(false);
        if (err instanceof SandboxApiError) {
          setApplyError({
            status: err.status,
            code: err.code,
            message: err.message,
            issues: err.issues,
          });
        } else {
          setApplyError({
            code: "restore_request_error",
            message:
              err instanceof Error
                ? err.message
                : "Ошибка сети при отправке POST /api/restore-stand-i.",
            issues: [],
          });
        }
      } finally {
        setSubmittingRestore(false);
      }
    },
    [attachToJob, isJobRunning],
  );

  const handleApply = useCallback(
    async (draft: SandboxDesiredState | null, totalLocalErrors: number) => {
      if (!draft || isJobRunning) {
        return;
      }

      if (totalLocalErrors > 0) {
        const issues = draft.servers.flatMap((srv, idx) =>
          validateServerLocal(srv).map((msg) => ({
            path: `servers[${idx}] (${srv.host_name})`,
            code: "local_validation",
            message: msg,
          })),
        );
        setApplyError({
          status: 422,
          code: "local_validation",
          message:
            "Исправьте ошибки валидации U01/live в карточках серверов перед применением.",
          issues,
        });
        return;
      }

      setSubmittingApply(true);
      setApplyError(null);
      try {
        const startedJob = await applyState(draft);
        attachToJob(startedJob);
      } catch (err) {
        if (err instanceof SandboxApiError) {
          setApplyError({
            status: err.status,
            code: err.code,
            message: err.message,
            issues: err.issues,
          });
        } else {
          setApplyError({
            code: "apply_request_error",
            message:
              err instanceof Error
                ? err.message
                : "Ошибка сети при отправке POST /api/apply.",
            issues: [],
          });
        }
        // Draft is NEVER reset on error.
      } finally {
        setSubmittingApply(false);
      }
    },
    [attachToJob, isJobRunning],
  );

  const dismissApplyPanel = useCallback(() => {
    setApplyError(null);
    if (!isJobRunning) {
      setActiveJob(null);
      setJobSteps([]);
    }
  }, [isJobRunning]);

  return {
    activeJob,
    jobSteps,
    applyError,
    usingPollingFallback,
    isJobRunning,
    restoreDialogOpen,
    setRestoreDialogOpen,
    submittingRestore,
    handleApply,
    handleConfirmRestoreStandI,
    dismissApplyPanel,
  };
}
