import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: "/api/broker/:path*",
        destination: `${process.env.NEXT_PUBLIC_BROKER_URL ?? "http://localhost:8700"}/:path*`,
      },
    ];
  },
};

export default nextConfig;
