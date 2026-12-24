"use client";

import useSWR from "swr";
import { errorHandlingFetcher } from "@/lib/fetcher";
import { buildApiPath } from "@/lib/urlBuilder";
import { formatDateForApiParam } from "@/lib/dateUtils";
import { SWR_KEYS } from "@/lib/swr-keys";
import type { SystemUsageResponse } from "@/lib/usage/systemUsage";
import type { DateRange } from "@opal/components";

export function useSystemUsage(range?: DateRange) {
  const url = buildApiPath(SWR_KEYS.adminSystemUsage, {
    start: range?.from ? formatDateForApiParam(range.from) : undefined,
    end: range?.to ? formatDateForApiParam(range.to) : undefined,
  });
  const { data, error, isLoading, mutate } = useSWR<SystemUsageResponse, Error>(
    url,
    errorHandlingFetcher,
    { revalidateOnFocus: false }
  );

  return { usage: data, isLoading, error, refetch: mutate };
}
