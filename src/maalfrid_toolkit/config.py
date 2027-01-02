import os

from dotenv import load_dotenv

load_dotenv()

# number of worker processe
num_parallel_processes = int(os.getenv("MAALFRID_TOOLKIT_NUM_PROCESSES", 5))

# paragraphs in at least this many documents of a domain and content type are boilerplate
dedup_min_docs = 3

# Justext options
## The default set of options used in Maalfrid since 2020
JUSTEXT_CONFIG_PRECISION = {
    "MAX_LINK_DENSITY": 0.4,
    "MAX_HEADING_DISTANCE": 150,
    "LENGTH_LOW": 70,
    "LENGTH_HIGH": 200,
    "STOPWORDS_LOW": 0.30,
    "STOPWORDS_HIGH": 0.32,
    "NO_HEADINGS": False
}

## A more recall-optimized set of options
JUSTEXT_CONFIG_RECALL = {
    "MAX_LINK_DENSITY": 0.4,
    "MAX_HEADING_DISTANCE": 150,
    "LENGTH_LOW": 30,
    "LENGTH_HIGH": 90,
    "STOPWORDS_LOW": 0.2,
    "STOPWORDS_HIGH": 0.3,
    "NO_HEADINGS": False
}

JUSTEXT_CONFIG_SETS = { "precision": JUSTEXT_CONFIG_PRECISION, "recall": JUSTEXT_CONFIG_RECALL, }

# DIR
current_dir = os.path.dirname(os.path.abspath(__file__))
output_dir = os.getenv("MAALFRID_TOOLKIT_OUTPUT_DIR", current_dir)
JUSTEXT_STOPLISTS_DIR = os.path.join(current_dir, 'models/stoplists_justext/')

# Other
LANGUAGE_FILTER_DIR = os.path.join(current_dir, 'models/language_filter/')
SUPPORTED_CONTENT_TYPES = ['text/html', 'application/pdf', 'application/msword', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'application/vnd.oasis.opendocument.text-master']

# crawler options
user_agent = os.getenv("MAALFRID_TOOLKIT_USER_AGENT", "test-agent")
prefix = os.getenv("MAALFRID_TOOLKIT_CRAWL_PREFIX", "test-prefix")
crawlhost = os.getenv("MAALFRID_TOOLKIT_CRAWL_HOST", 'localhost')
wget_location = os.getenv("MAALFRID_TOOLKIT_WGET_LOCATION", "wget")

# render proxy options (mitmproxy + Playwright, see render_proxy.py)
mitmdump_location = os.getenv("MAALFRID_TOOLKIT_MITMDUMP_LOCATION", "mitmdump")
mitmproxy_ca_cert = os.getenv("MAALFRID_TOOLKIT_MITMPROXY_CA_CERT", os.path.expanduser("~/.mitmproxy/mitmproxy-ca-cert.pem"))
render_mode = os.getenv("MAALFRID_TOOLKIT_RENDER_MODE", "never_render")

# DB options (use environment variables)
database = os.getenv("MAALFRID_TOOLKIT_POSTGRES_DB", "")
host = os.getenv("MAALFRID_TOOLKIT_POSTGRES_HOST", "")
port = os.getenv("MAALFRID_TOOLKIT_POSTGRES_PORT", "")
user = os.getenv("MAALFRID_TOOLKIT_POSTGRES_USER", "")
password = os.getenv("MAALFRID_TOOLKIT_POSTGRES_PASSWORD", "")
sslmode = os.getenv("MAALFRID_TOOLKIT_POSTGRES_SSLMODE", "")
sslrootcert = os.getenv("MAALFRID_TOOLKIT_POSTGRES_SSLROOTCERT", "")
sslcert = os.getenv("MAALFRID_TOOLKIT_POSTGRES_SSLCERT", "")
sslkey = os.getenv("MAALFRID_TOOLKIT_POSTGRES_SSLKEY", "")

# stopword filter
stopword_filters = ['Arabic', 'Danish', 'German', 'English', 'Estonian', 'Persian', 'Finnish', 'French', 'Icelandic', 'Italian', 'Norwegian_NRK', 'Polish', 'Romanian', 'Russian', 'sma', 'sme', 'smj', 'smn', 'sms', 'Somali', 'Spanish', 'Swedish', 'Turkish', 'Urdu', 'Vietnamese']
