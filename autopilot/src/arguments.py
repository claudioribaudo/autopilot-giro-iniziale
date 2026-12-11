import argparse, json


def str2json(s): return json.loads(s)


def str2bool(v):
    if isinstance(v, bool): return v
    return str(v).lower() in ('yes', 'true', 't', 'y', '1')


parser = argparse.ArgumentParser()

# REST
parser.add_argument('--portsToExpose', dest='ports_to_expose', type=str, required=False)

# Outgoing HTTP: base URLs of the other services (ALIDA does not inject them)
parser.add_argument('--simulator_url', dest='simulator_url', type=str, required=True)
parser.add_argument('--ml_url', dest='ml_url', type=str, required=True)

# Analysis / execution parameters
parser.add_argument('--quality_threshold', dest='quality_threshold', type=float, required=False, default=0.85)
parser.add_argument('--batch_size', dest='batch_size', type=float, required=False, default=50)
parser.add_argument('--automate', dest='automate', type=str2bool, required=False, default=False)

args, unknown = parser.parse_known_args()
