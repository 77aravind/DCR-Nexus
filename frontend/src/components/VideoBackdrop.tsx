"use client";

interface VideoBackdropProps {
  src?: string;
}

export default function VideoBackdrop({ src = "/videos/frontendvideo.mp4" }: VideoBackdropProps) {
  return (
    <div className="pointer-events-none fixed inset-0 -z-10 overflow-hidden bg-slate-950">
      <video
        autoPlay
        loop
        muted
        playsInline
        preload="auto"
        className="h-full w-full object-cover"
      >
        <source src={src} type="video/mp4" />
      </video>
      {/* Clean neutral scrim for crisp readability without color casts */}
      <div className="absolute inset-0 bg-slate-950/50 backdrop-blur-[1px]" />
    </div>
  );
}
