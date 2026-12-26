import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

// Verify the actual route configuration with isolated page components.
jest.mock('./pages/HomePage.jsx', () => () => 'HomePage');
jest.mock('./pages/AiToolsPage.jsx', () => () => 'AiToolsPage');
jest.mock('./pages/ResumeFromScratchPage', () => () => 'ResumeFromScratchPage');
jest.mock('./pages/AiTailorPage', () => () => 'AiTailorPage');
jest.mock('./pages/ResumeEvaluator', () => () => 'ResumeEvaluator');
jest.mock('./pages/CoverLetterGeneratorPage', () => () => 'CoverLetterGeneratorPage');
jest.mock('./pages/MockInterviewPage', () => () => 'MockInterviewPage');
jest.mock('./pages/LoginPage', () => () => 'LoginPage');
jest.mock('./pages/Pricing', () => () => 'Pricing');
jest.mock('./pages/FeaturesPage', () => () => 'FeaturesPage');
jest.mock('./components/ProtectedRoute', () => ({ children }: { children: React.ReactNode }) => children);
jest.mock('./pages/AtsXrayPage', () => () => 'AtsXrayPage');
jest.mock('./pages/AdminDashboardPage', () => () => 'AdminDashboardPage');
jest.mock('./pages/LinkedInOptimizerPage', () => () => 'LinkedInOptimizerPage');
jest.mock('./pages/ColdOutreachPage', () => () => 'ColdOutreachPage');
jest.mock('./pages/CareerRoadmapPage', () => () => 'CareerRoadmapPage');
jest.mock('./pages/BulletRewriterPage', () => () => 'BulletRewriterPage');
jest.mock('./pages/JobFitScorePage', () => () => 'JobFitScorePage');
jest.mock('./pages/ResignationLetterPage', () => () => 'ResignationLetterPage');
jest.mock('./pages/ResumeDiffPage', () => () => 'ResumeDiffPage');
jest.mock('./pages/ReferralPage', () => () => 'ReferralPage');
jest.mock('./pages/UsageHistoryPage', () => () => 'UsageHistoryPage');
jest.mock('./pages/ProjectVisualizerPage', () => () => 'ProjectVisualizerPage');
jest.mock('./pages/ResumeVaultPage', () => () => 'ResumeVaultPage');
jest.mock('./components/MainLayout', () => ({ children }: { children: React.ReactNode }) => children);

test('routes to the local resume tailoring page', () => {
  render(<MemoryRouter initialEntries={['/ai-tailor']}><App /></MemoryRouter>);
  expect(screen.getByText('AiTailorPage')).toBeInTheDocument();
});
