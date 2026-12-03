# Overleaf MCP worker

This separate Docker worker connects MCP clients to multiple Overleaf projects through
Overleaf Git. It is based on the Git-backed approach of
[tamirSida/overleaf_MCP](https://github.com/tamirSida/overleaf_MCP), with a smaller set of
tools focused on safely reading and editing existing LaTeX files. The code here is independent
and uses Python's standard library, Git and a local LaTeX installation in the image.

The dashboard's local Chrome queue uses the same MCP worker's `compile_latex` tool. Paste
reference LaTeX in dashboard **Settings**, build this image, and select roles in **Roles**.
For each role, the app creates a LaTeX variant, asks this worker to compile it, stores both
LaTeX and PDF in the database, and uploads the PDF to the opened application form. This
compilation path needs Docker and the image, but does not need Overleaf credentials. Git
credentials are needed only for the project-file tools below.

## Set up

Overleaf Git access must be enabled for your account. For each project, copy the project ID
from its Overleaf URL and generate a Git token in Overleaf's **Menu → Git** screen.

From this folder:

```sh
cp projects.example.json projects.json
cp .env.example .env
mkdir -p cache
docker build -t jobs-overleaf-worker .
```

Edit `projects.json` with project aliases, IDs and token environment variable names. Edit
`.env` with the corresponding tokens. These two files and `cache/` are gitignored. Keep the
files private. The token is passed to Git through an askpass helper; it is never placed in a
Git remote URL or MCP output.

## Connect an MCP client

The worker uses MCP over standard input/output. Configure your MCP client to run the command
below, replacing `/ABS/PATH/overleaf-worker` with the absolute path to this folder:

```sh
docker run --rm -i \
  --user "$(id -u):$(id -g)" \
  --env-file /ABS/PATH/overleaf-worker/.env \
  -v /ABS/PATH/overleaf-worker/projects.json:/config/projects.json:ro \
  -v /ABS/PATH/overleaf-worker/cache:/cache \
  jobs-overleaf-worker
```

For clients that take a command and argument array, use `docker` as the command and each
space-separated item after `docker` as an argument. Replace the `$(id ...)` expressions with
your numeric user and group IDs in such a config. Keep `-i`; MCP needs stdin. One client
process should own a cache directory at a time. Use a distinct cache mount for concurrent
clients.

The tools are `list_projects`, `list_files`, `sync_project`, `read_file`, `edit_file`,
`rewrite_file` and `compile_latex`. Edits pull the latest version, require a unique exact text match (or an exact
`expected_content` for rewrites), commit, and push. A failed push leaves its commit in the
cache for inspection, and further edits stop until it is resolved. Reads also sync first.

The dashboard's generated variants are stored in its database. The worker's Git tools can
also inspect and edit separate Overleaf projects when configured. Application submissions
remain manual, after reviewing the open browser tab and generated PDF.

## Check locally

```sh
python3 -m unittest discover -s overleaf-worker -p 'test_*.py'
```

This checks protocol shapes and edit guards without contacting Overleaf. A live connection
requires your own project ID and Git token.
