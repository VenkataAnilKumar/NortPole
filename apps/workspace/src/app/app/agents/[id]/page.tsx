import AgentPage from "@/views/AgentPage/page";

export interface PageProps {
  params: Promise<{ id: string }>;
}

export default async function Page({ params }: PageProps) {
  const { id } = await params;
  // Anything but a plain number is no agent, and the page says so.
  return <AgentPage agentId={/^[1-9]\d{0,8}$/.test(id) ? Number(id) : null} />;
}
