// Container-only browser origin; production uses web/next.config.ts.
const config = {
  reactStrictMode: true,
  allowedDevOrigins: ['host.docker.internal'],
  async rewrites() {
    return [{source: '/api/:path*', destination: 'http://api:8000/api/:path*'}];
  },
};
export default config;
