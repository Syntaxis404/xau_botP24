import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Toaster } from "@/components/ui/toaster";
import AppShell from "@/components/layout/AppShell";
import Dashboard from "@/components/Dashboard";
import { BotDataProvider } from "@/store/BotDataProvider";

const queryClient = new QueryClient();

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <BotDataProvider>
          <AppShell>
            {({ activeSection }) => (
              <div className="p-4 md:p-6">
                <Dashboard activeSection={activeSection} />
              </div>
            )}
          </AppShell>
        </BotDataProvider>
        <Toaster />
      </TooltipProvider>
    </QueryClientProvider>
  );
}
