"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  batchesGetQueryKey,
  batchesUploadMutation,
  type CampaignOut,
  campaignsListOptions,
  type ModelVersionOut,
  modelsListOptions,
  productsListOptions,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import {
  Controller,
  type UseFormReturn,
  useForm,
  useWatch,
} from "react-hook-form";
import { z } from "zod";
import { BatchFormat } from "@/components/batches/batch-format";
import { ScoringModelField } from "@/components/communications/scoring-model-field";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  BATCH_FILE_TYPES,
  BATCH_MAX_MIB,
  BATCH_MAX_RECORDS,
  BATCH_NAME_MAX_CHARS,
  batchFileProblem,
  batchHref,
} from "@/lib/batches";
import { campaignLabel } from "@/lib/format";
import { activeModels, modelOptionLabel } from "@/lib/models";

const CHOOSE_FILE = "Choose a .jsonl, .csv or .zip file";

function isFile(value: unknown): value is File {
  return typeof File !== "undefined" && value instanceof File;
}

const schema = z.object({
  file: z
    .custom<File | null>((value) => value === null || isFile(value))
    .superRefine((file, ctx) => {
      const problem = file ? batchFileProblem(file) : CHOOSE_FILE;
      if (problem) {
        ctx.addIssue({ code: "custom", message: problem });
      }
    }),
  name: z
    .string()
    .trim()
    .max(
      BATCH_NAME_MAX_CHARS,
      `A name is at most ${BATCH_NAME_MAX_CHARS} characters`,
    ),
  campaign_id: z.string(),
  model: z.string(),
  prompt_style: z.string(),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
type UploadFormApi = UseFormReturn<Values, unknown, Parsed>;

const EMPTY: Values = {
  file: null,
  name: "",
  campaign_id: "",
  model: "",
  prompt_style: "",
};

/** The fields a refusal may name (a 422's `fields`), each shown under its control. */
const NAMES = [
  "file",
  "name",
  "campaign_id",
  "model",
  "prompt_style",
] as const satisfies readonly (keyof Values)[];

/**
 * Campaigns a record can still go to: active, of a product not archived.
 * Every product starts with one called "Default", so each is named with its
 * product.
 */
function openCampaigns(
  campaigns: readonly CampaignOut[],
  activeProductIds: ReadonlySet<string>,
): CampaignOut[] {
  return campaigns.filter(
    (c) => c.status === "active" && activeProductIds.has(c.product_id),
  );
}

/**
 * The upload page's form: a batch file in communication import format v1
 * and the defaults its records take (ADR-0025). The API stages the file and
 * answers at once; the batch's page then follows its records as the worker
 * ingests them. Uploading needs `communications.ingest`; anyone else is told
 * who can.
 */
export function BatchUploadForm({ canIngest }: { canIngest: boolean }) {
  return canIngest ? <UploadForm /> : <UploadNotAllowed />;
}

function UploadNotAllowed() {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload a batch</CardTitle>
        <CardDescription>
          A file of communications, exported from a dialer, a CRM or a call
          recorder.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <p className="text-sm text-muted-foreground">
          Batches are uploaded by owners, admins and analysts. Ask one of them
          to upload the file.
        </p>
      </CardContent>
    </Card>
  );
}

/**
 * Sends the file and its defaults, then opens the batch it started. The
 * form starts afresh after an upload: Next keeps the page (Activity), and
 * going back to it must not offer the same file for a second upload.
 */
function UploadForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  // Remounts the file input, which empties it: a file input cannot be reset.
  const [picker, setPicker] = useState(0);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: EMPTY,
  });

  const upload = useMutation({
    ...batchesUploadMutation(),
    onSuccess: (data) => {
      form.reset(EMPTY);
      setPicker((n) => n + 1);
      setNotice(null);
      // The list shows the new batch; its records are ingested afterwards.
      invalidateAfter(queryClient, "batchUploaded");
      const created = data.data;
      if (created) {
        // The batch's page opens on what the upload returned, then follows it.
        queryClient.setQueryData(
          batchesGetQueryKey({ path: { batch_id: created.id } }),
          data,
        );
        router.push(batchHref(created.id));
      }
    },
    // A file the API cannot read at all (its header, its quoting, its size,
    // its records) is a 422 naming `file`; a default it does not know names
    // its field. Nothing was stored.
    onError: (error) => {
      const fields = fieldMessages(error);
      const named = NAMES.filter((name) => fields[name]);
      for (const name of named) {
        form.setError(name, { message: fields[name] });
      }
      setNotice(named.length > 0 ? null : problemMessage(error));
    },
  });

  const onSubmit = form.handleSubmit((values) => {
    // The schema refuses a form without a file; this narrows it for the request.
    if (!values.file) {
      return;
    }
    setNotice(null);
    upload.mutate({
      body: {
        file: values.file,
        name: values.name || undefined,
        campaign_id: values.campaign_id || undefined,
        model: values.model || undefined,
        prompt_style: (values.model && values.prompt_style) || undefined,
      },
    });
  });

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      className="space-y-6"
      data-testid="batch-upload-form"
    >
      <FileCard form={form} picker={picker} uploading={upload.isPending} />
      <DefaultsCard form={form} />
      <div className="flex items-center gap-4">
        <Button type="submit" disabled={upload.isPending}>
          {upload.isPending ? "Uploading…" : "Upload batch"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="batch-upload-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}

/** The file, which the browser keeps until the input is remounted (`picker`), and a name. */
function FileCard({
  form,
  picker,
  uploading,
}: {
  form: UploadFormApi;
  picker: number;
  uploading: boolean;
}) {
  const ids = { file: useId(), name: useId() };
  const { errors } = form.formState;
  return (
    <Card>
      <CardHeader>
        <CardTitle>File</CardTitle>
        <CardDescription>
          Each record becomes one communication, checked on its own: a record
          that is not valid is rejected and the rest go ahead.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-6">
          <Controller
            name="file"
            control={form.control}
            render={({ field, fieldState }) => (
              <Field data-invalid={fieldState.error ? true : undefined}>
                <FieldLabel htmlFor={ids.file}>Batch file</FieldLabel>
                <Input
                  key={picker}
                  id={ids.file}
                  type="file"
                  accept={BATCH_FILE_TYPES.join(",")}
                  name={field.name}
                  ref={field.ref}
                  onBlur={field.onBlur}
                  onChange={(e) => field.onChange(e.target.files?.[0] ?? null)}
                  // A file chosen mid-upload would not be the one sent.
                  disabled={uploading}
                  aria-invalid={fieldState.error ? true : undefined}
                />
                <FieldDescription>
                  JSONL, CSV or a zip of .txt transcripts and .eml emails, up to{" "}
                  {BATCH_MAX_RECORDS.toLocaleString("en")} records and{" "}
                  {BATCH_MAX_MIB} MiB.
                </FieldDescription>
                {fieldState.error ? (
                  <FieldError>{fieldState.error.message}</FieldError>
                ) : null}
              </Field>
            )}
          />
          <Field data-invalid={errors.name ? true : undefined}>
            <FieldLabel htmlFor={ids.name}>Name (optional)</FieldLabel>
            <Input
              id={ids.name}
              placeholder="November calls"
              {...form.register("name")}
              aria-invalid={errors.name ? true : undefined}
            />
            <FieldDescription>
              How the batches list names it; without a name, by when it was
              uploaded.
            </FieldDescription>
            {errors.name ? (
              <FieldError>{errors.name.message}</FieldError>
            ) : null}
          </Field>
        </div>
        <BatchFormat />
      </CardContent>
    </Card>
  );
}

/** What the Model choice means for a record that names no model of its own. */
function batchModelHint(
  models: readonly ModelVersionOut[],
  model: string,
): string {
  const chosen = activeModels(models).find((m) => m.name === model);
  return chosen
    ? `A record that names no model of its own is scored with ${modelOptionLabel(chosen)}.`
    : "A record that names no model is scored with the model its campaign's current policy version names, else the default.";
}

/**
 * What a record takes when it leaves these out: a campaign, named with its
 * product, and a model and prompt style as the score page offers them. An
 * empty model names none: each record is scored with its campaign's model,
 * else the default, decided as it is ingested (ADR-0030). The lists are
 * read afresh: a campaign created a moment ago must be offered.
 */
function DefaultsCard({ form }: { form: UploadFormApi }) {
  const ids = { campaign: useId() };
  const { errors } = form.formState;
  const campaigns = useQuery({
    ...campaignsListOptions({ query: {} }),
    staleTime: 0,
  });
  const products = useQuery({
    ...productsListOptions({ query: { include_archived: false } }),
    staleTime: 0,
  });
  const models = useQuery({ ...modelsListOptions(), staleTime: 0 });
  const campaignRows = openCampaigns(
    campaigns.data?.data ?? [],
    new Set((products.data?.data ?? []).map((p) => p.id)),
  );
  const model = useWatch({ control: form.control, name: "model" });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Defaults</CardTitle>
        <CardDescription>
          What a record takes when it leaves these out. The campaign applies
          only to records that name no product or campaign of their own.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2">
        <Field data-invalid={errors.campaign_id ? true : undefined}>
          <FieldLabel htmlFor={ids.campaign}>Campaign</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.campaign}
            {...form.register("campaign_id")}
            aria-invalid={errors.campaign_id ? true : undefined}
          >
            <NativeSelectOption value="">
              None: each record names its own
            </NativeSelectOption>
            {campaignRows.map((c) => (
              <NativeSelectOption key={c.id} value={c.id}>
                {campaignLabel(c)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {errors.campaign_id ? (
            <FieldError>{errors.campaign_id.message}</FieldError>
          ) : null}
        </Field>
        <ScoringModelField
          models={models.data?.data ?? []}
          model={model}
          modelField={form.register("model", {
            // A prompt style belongs to its model.
            onChange: () => form.setValue("prompt_style", ""),
          })}
          styleField={form.register("prompt_style")}
          emptyLabel="Each record's campaign model, else the default"
          description={batchModelHint(models.data?.data ?? [], model)}
          modelError={errors.model?.message}
          styleError={errors.prompt_style?.message}
        />
      </CardContent>
    </Card>
  );
}
