"use client";

import {
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { NativeSelectOption } from "@/components/ui/native-select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  isVerdict,
  REVIEW_LABEL_NAMES,
  REVIEW_LABELS,
  VERDICT_LABELS,
  VERDICT_VALUES,
  type Verdict,
} from "@/lib/reviews";

/** The verdict radio buttons: interested → continue, not interested → stop. */
export function VerdictRadioGroup({
  value,
  onChange,
  error,
}: {
  value: Verdict | null | undefined;
  onChange: (verdict: Verdict) => void;
  error?: string;
}) {
  return (
    <FieldSet data-invalid={error ? true : undefined} className="gap-2">
      <FieldLegend variant="label">Verdict</FieldLegend>
      <RadioGroup
        // null keeps the group controlled while nothing is chosen yet
        value={value ?? null}
        onValueChange={(next) => {
          if (isVerdict(next)) {
            onChange(next);
          }
        }}
        aria-invalid={error ? true : undefined}
      >
        {VERDICT_VALUES.map((verdict) => (
          <FieldLabel key={verdict} className="font-normal">
            <RadioGroupItem value={verdict} />
            {VERDICT_LABELS[verdict]}
          </FieldLabel>
        ))}
      </RadioGroup>
      {error ? <FieldError>{error}</FieldError> : null}
    </FieldSet>
  );
}

/** The options of a label select, after the empty option the caller names. */
export function LabelOptions({ empty }: { empty: string }) {
  return (
    <>
      <NativeSelectOption value="">{empty}</NativeSelectOption>
      {REVIEW_LABELS.map((label) => (
        <NativeSelectOption key={label} value={label}>
          {REVIEW_LABEL_NAMES[label]}
        </NativeSelectOption>
      ))}
    </>
  );
}
