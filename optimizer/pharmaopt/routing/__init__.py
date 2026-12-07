"""Heterogeneous-fleet VRP with time windows and cold-chain constraints."""

from .construct import insertion_heuristic, nearest_neighbor, savings
from .evaluate import Evaluator, Solution
from .localsearch import local_search, neighbor_lists
from .metaheuristics import ALGORITHMS, RunResult
from .model import VRPInstance, VehicleType, default_fleet, generate_instance, instance_from_network
from .validate import validate

CONSTRUCTORS = {
    "Insertion": insertion_heuristic,
    "Savings": savings,
    "NearestNeighbor": nearest_neighbor,
}

__all__ = [
    "ALGORITHMS",
    "CONSTRUCTORS",
    "Evaluator",
    "RunResult",
    "Solution",
    "VRPInstance",
    "VehicleType",
    "default_fleet",
    "generate_instance",
    "instance_from_network",
    "local_search",
    "neighbor_lists",
    "validate",
]
