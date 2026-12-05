-- Supabase setup for the ESP32-CAM dwell-time security system.
-- Run in the Supabase SQL editor, then create a PUBLIC storage bucket
-- named "captured_images".

create table if not exists pending_images (
  id          uuid primary key default gen_random_uuid(),
  device_id   uuid not null,               -- set by the firmware (DEVICE_ID)
  image_path  text not null,               -- object path in the bucket
  status      text not null default 'pending',  -- pending | processed | failed
  created_at  timestamptz default now()
);

create table if not exists keamanan_logs (
  id               uuid primary key default gen_random_uuid(),
  device_id        uuid not null,
  created_at       timestamptz default now(),
  image_url        text not null,           -- annotated + timestamped photo
  confidence       real,
  person_count     integer,
  status           text not null default 'unacknowledged',
                   -- unacknowledged | acknowledged | resolved | false_alarm
  acknowledged_by  uuid,
  acknowledged_at  timestamptz,
  notes            text
);

create table if not exists rejected_detections (
  id                uuid primary key default gen_random_uuid(),
  device_id         uuid,
  image_url         text,
  detected_objects  text,                   -- e.g. "car(87%), boat(41%)" or "none"
  object_count      integer,
  created_at        timestamptz default now()
);

create index if not exists idx_pending_status on pending_images (status, created_at);
create index if not exists idx_keamanan_logs_device_created on keamanan_logs (device_id, created_at);
