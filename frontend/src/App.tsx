import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import { ProtectedRoute } from "@/routes/ProtectedRoute";
import {
  LoginPage,
  RegisterPage,
  ForgotPasswordPage,
  ResetPasswordPage,
} from "@/features/auth/AuthPages";
import { DashboardPage } from "@/features/dashboard/DashboardPage";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { DocumentUploadPage } from "@/features/documents/DocumentUploadPage";
import { DocumentAnalysisPage } from "@/features/extraction/DocumentAnalysisPage";
import { ValidationPage } from "@/features/validation/ValidationPage";
import { ProcessingWorkspacePage } from "@/features/processing/ProcessingWorkspacePage";
import { CadGenerationPage } from "@/features/cad-generation/CadGenerationPage";
import { BbsSchedulesPage } from "@/features/schedules/BbsSchedulesPage";
import { ReviewApprovalPage } from "@/features/review/ReviewApprovalPage";
import { SettingsPage } from "@/features/settings/SettingsPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 10_000,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />

          <Route element={<ProtectedRoute />}>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/documents" element={<DocumentUploadPage />} />
            <Route path="/analysis" element={<DocumentAnalysisPage />} />
            <Route path="/validation" element={<ValidationPage />} />
            <Route path="/processing" element={<ProcessingWorkspacePage />} />
            <Route path="/cad-generation" element={<CadGenerationPage />} />
            <Route path="/schedules" element={<BbsSchedulesPage />} />
            <Route path="/review" element={<ReviewApprovalPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
      <Toaster position="top-right" richColors />
    </QueryClientProvider>
  );
}

export default App;
