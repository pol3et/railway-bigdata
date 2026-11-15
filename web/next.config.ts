import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [{
      source: "/api/:path*",
      destination: `${process.env.RAIL_API_URL ?? "http://api:8000"}/api/:path*`,
    }];
  },
};

export default config;
