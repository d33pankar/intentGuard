"use client";

import {
  type CalibrationOut,
  type ModelVersionDetailOut,
  modelsGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import type { UseFormRegisterReturn } from "react-hook-form";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { problemMessage } from "@/lib/api/errors";
import {
  ownCalibration,
  ownStyle,
  styleClause,
} from "@/lib/experiments/calibration";
import {
  calibrationMethodLabel,
  scoreKindLabel,
} from "@/lib/experiments/vocabulary";

/*
 * Which score a policy version's band and threshold read (ADR-0031): raw,
 * or calibrated. A version on calibrated scores names its model (the
 * default model may be named too, which pins it), and that model has a
 * calibration for its default prompt style. A version that names no model
 * follows the default model on raw scores.
 */

/** The model the version names: how the form calls it. */
export interface NamedModel {
  id: string;
  /** "Acme TF-IDF (acme-tfidf v2)", as the Model select offers it. */
  label: string;
}

/** Whether the named model has a calibration for its default style, once read. */
export type Calibrated =
  | { state: "unnamed" }
  | { state: "unknown"; reason: unknown }
  | { state: "pending" }
  | { state: "missing"; model: ModelVersionDetailOut }
  | {
      state: "available";
      model: ModelVersionDetailOut;
      calibration: CalibrationOut;
    };

/** Reads the named model's calibrations (`models_get`); nothing when no model is named. */
export function useCalibrated(model: NamedModel | undefined): Calibrated {
  const detail = useQuery({
    ...modelsGetOptions({ path: { model_id: model?.id ?? "" } }),
    enabled: Boolean(model),
  });
  if (!model) {
    return { state: "unnamed" };
  }
  if (detail.isPending) {
    return { state: "pending" };
  }
  const read = detail.data?.data;
  if (!read) {
    return { state: "unknown", reason: detail.error };
  }
  const calibration = ownCalibration(read);
  return calibration
    ? { state: "available", model: read, calibration }
    : { state: "missing", model: read };
}

/** Whether the form may offer calibrated scores: only for a named model calibrated for its style. */
export function offersCalibrated(calibrated: Calibrated): boolean {
  return calibrated.state === "available";
}

function missingClause(style: string): string {
  return style === "" ? "" : `${styleClause(style)}, its default`;
}

/** What the field says about the named model's calibration, in a sentence. */
export function calibrationNote(
  model: NamedModel | undefined,
  calibrated: Calibrated,
): string {
  const name = model?.label ?? "";
  switch (calibrated.state) {
    case "unnamed":
      return "Only raw scores are offered: a version on calibrated scores names its model. Choose one (the default model can be named too, which pins it).";
    case "available": {
      const { calibration } = calibrated;
      return `Calibrated scores are offered: ${name} is calibrated${styleClause(calibration.prompt_style)} (${calibrationMethodLabel(calibration.method)}, fitted on ${calibration.fit.dataset} v${calibration.fit.version}).`;
    }
    case "missing":
      return `Only raw scores are offered: ${name} has no calibration${missingClause(ownStyle(calibrated.model))}.`;
    case "pending":
      return `Reading whether ${name} is calibrated…`;
    default:
      return `Only raw scores are offered: whether ${name} is calibrated could not be read (${problemMessage(calibrated.reason)}).`;
  }
}

/** The API's word for a calibrated version that names no model (`score_kind`). */
const NEEDS_MODEL = "model_version_id";

/**
 * Why the API refused calibrated scores (422 `score_kind`), in the
 * screen's words: the version names no model, or its model has no
 * calibration for its default prompt style.
 */
export function scoreKindRefusal(
  fieldMessage: string,
  model: NamedModel | undefined,
): string {
  if (fieldMessage.includes(NEEDS_MODEL) || !model) {
    return "Calibrated scores need the version to name its model: choose one in the Model select (the default model can be named too), or read raw scores.";
  }
  return `${model.label} has no calibration for its default prompt style, so calibrated scores were refused (the models were read again). Choose raw scores, or a model whose page shows a calibration.`;
}

/** Why the form's kind would be refused as it stands, if it would: shown before saving. */
function warning(value: string, calibrated: Calibrated): string | null {
  if (value !== "calibrated") {
    return null;
  }
  if (calibrated.state === "unnamed") {
    return "This version would be refused on calibrated scores: it names no model. Choose a model, or raw scores.";
  }
  if (calibrated.state === "missing") {
    return "This version would be refused on calibrated scores: its model has no calibration. Choose raw scores, or a calibrated model.";
  }
  return null;
}

export function ScoreKindField({
  model,
  calibrated,
  value,
  registration,
  error,
}: {
  model: NamedModel | undefined;
  calibrated: Calibrated;
  /** The kind the form holds now: a calibrated one stays offered until changed. */
  value: string;
  registration: UseFormRegisterReturn<"score_kind">;
  error: string | undefined;
}) {
  const offered = offersCalibrated(calibrated);
  const warned = warning(value, calibrated);
  return (
    <Field className="sm:col-span-3" data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor="policy-score-kind">Score</FieldLabel>
      <NativeSelect
        className="w-full"
        id="policy-score-kind"
        {...registration}
        // Controlled: a kind set before its option is rendered (a run's
        // calibrated scores filled while the model is unread) still shows.
        value={value}
        aria-invalid={error ? true : undefined}
      >
        <NativeSelectOption value="raw">
          {scoreKindLabel("raw")}
        </NativeSelectOption>
        {offered || value === "calibrated" ? (
          <NativeSelectOption value="calibrated">
            {scoreKindLabel("calibrated")}
          </NativeSelectOption>
        ) : null}
      </NativeSelect>
      <FieldDescription data-testid="policy-score-kind-note">
        The score the band and the threshold read.{" "}
        {calibrationNote(model, calibrated)}
      </FieldDescription>
      {warned && !error ? (
        <p
          className="text-sm text-destructive"
          data-testid="policy-score-kind-warning"
        >
          {warned}
        </p>
      ) : null}
      {error ? <FieldError role="alert">{error}</FieldError> : null}
    </Field>
  );
}
