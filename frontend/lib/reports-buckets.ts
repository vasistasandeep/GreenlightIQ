const BUCKET_PATTERN = /^\s*\d+(\s*,\s*\d+)*\s*$/;

/** Validate the optional ageing-bucket override; returns an error message or null. */
export function validateBuckets(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  if (!BUCKET_PATTERN.test(value)) {
    return "Buckets must be comma-separated whole days, e.g. 7,30.";
  }
  const days = value.split(",").map((p) => Number(p.trim()));
  if (days.some((d) => d < 0 || d > 36500)) {
    return "Bucket bounds must be between 0 and 36500 days.";
  }
  for (let i = 1; i < days.length; i += 1) {
    if (days[i] <= days[i - 1]) return "Bucket bounds must be strictly increasing.";
  }
  return null;
}
