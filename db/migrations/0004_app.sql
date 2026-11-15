SET LOCAL ROLE data_owner;
CREATE TABLE app.workspace (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z][a-z0-9_-]*$'),
    name text NOT NULL CHECK (btrim(name)<>''),
    kind text NOT NULL CHECK (kind IN ('system','team','personal','test')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app.user_account (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    display_name text NOT NULL CHECK (btrim(display_name)<>''),
    email text,
    platform_role text NOT NULL CHECK (platform_role IN ('admin','editor','reviewer')),
    preferences jsonb NOT NULL DEFAULT '{}' CHECK (
        jsonb_typeof(preferences)='object' AND preferences - ARRAY['theme','density','dock_width']='{}'
        AND (NOT preferences ? 'theme' OR (preferences->>'theme' IN ('light','dark','system')) IS TRUE)
        AND (NOT preferences ? 'density' OR (preferences->>'density' IN ('comfortable','compact')) IS TRUE)
        AND (NOT preferences ? 'dock_width' OR (jsonb_typeof(preferences->'dock_width')='number'
            AND (preferences->>'dock_width')::numeric>0))),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
    created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO app.workspace(slug,name,kind) VALUES ('system','System','system'),('team','Team','team');
-- Local identities only: no email, account credential or external identity.
INSERT INTO app.user_account(display_name,platform_role) VALUES
    ('Project owner','admin'),('Parser teammate','editor'),('Labelling teammate','reviewer');
RESET ROLE;
