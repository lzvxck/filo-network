import { api } from "@/lib/api";
import ChatWorkspace from "@/components/ChatWorkspace";

export default async function ChatPage() {
  const [threads, agents, channels] = await Promise.all([
    api.trajectories().catch(() => []),
    api.agents().catch(() => []),
    api.channels().catch(() => []),
  ]);

  return <ChatWorkspace initialThreads={threads} initialAgents={agents} initialChannels={channels} />;
}
