import argparse, json


def str2json(s): return json.loads(s)


def str2bool(v):
    if isinstance(v, bool): return v
    return str(v).lower() in ('yes', 'true', 't', 'y', '1')


parser = argparse.ArgumentParser()

# REST
parser.add_argument('--portsToExpose', dest='ports_to_expose', type=str, required=False)

# Endpoint ports (Designer HTTP circles). ALIDA passes the endpoint asset of the wired service as JSON
# {"dataset":{"type":"endpoint","details":{"url":"http://bda-BDA-SERVICE:80",...}},...}
parser.add_argument('--input-dataset-1', dest='input_dataset_1', type=str, required=False, default=None)  # simulator endpoint
parser.add_argument('--input-dataset-2', dest='input_dataset_2', type=str, required=False, default=None)  # speed-prediction endpoint
parser.add_argument('--output-dataset', dest='output_dataset', type=str, required=False, default=None)    # this service's endpoint

# Manual overrides of the base URLs (used instead of the endpoint ports when set)
parser.add_argument('--simulator_url', dest='simulator_url', type=str, required=False, default=None)
parser.add_argument('--ml_url', dest='ml_url', type=str, required=False, default=None)

# Analysis / execution parameters
parser.add_argument('--quality_threshold', dest='quality_threshold', type=float, required=False, default=0.85)
parser.add_argument('--batch_size', dest='batch_size', type=float, required=False, default=50)
parser.add_argument('--automate', dest='automate', type=str2bool, required=False, default=False)

args, unknown = parser.parse_known_args()
