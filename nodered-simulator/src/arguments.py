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
parser.add_argument('--input-dataset', dest='input_dataset', type=str, required=False, default=None)    # autopilot endpoint
parser.add_argument('--output-dataset', dest='output_dataset', type=str, required=False, default=None)  # this service's endpoint

# Manual override of the autopilot base URL (used instead of input-dataset when set)
parser.add_argument('--autopilot_url', dest='autopilot_url', type=str, required=False, default=None)

# Initial line configuration
parser.add_argument('--load_speed', dest='load_speed', type=float, required=False, default=5)
parser.add_argument('--pallet_speed', dest='pallet_speed', type=float, required=False, default=10)
parser.add_argument('--robot_speed', dest='robot_speed', type=float, required=False, default=4)
parser.add_argument('--max_queue_size', dest='max_queue_size', type=float, required=False, default=20)
parser.add_argument('--ready_packages', dest='ready_packages', type=float, required=False, default=500)
parser.add_argument('--ready_pallets', dest='ready_pallets', type=float, required=False, default=10)
parser.add_argument('--pallet_speed_cycle_seconds', dest='pallet_speed_cycle_seconds', type=float, required=False, default=300)

args, unknown = parser.parse_known_args()
