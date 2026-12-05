import ScriptRunner from './ScriptRunner';
import ZlibApiTester from './ZlibApiTester';
import type { ZlibDomain } from './api';

interface Props {
  domain: ZlibDomain;
}

export default function ToolsPage({ domain }: Props) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <ZlibApiTester domain={domain} />
      <ScriptRunner />
    </div>
  );
}
