import "server-only";
import { z } from "zod";

const schema = z.object({
  API_INTERNAL_URL: z.url().default("http://localhost:8000"),
  NODE_ENV: z
    .enum(["development", "test", "production"])
    .default("development"),
});

/** Server-side configuration, validated once. Never import from client code. */
export const serverEnv = schema.parse({
  API_INTERNAL_URL: process.env.API_INTERNAL_URL,
  NODE_ENV: process.env.NODE_ENV,
});
