
from web3 import Web3
from web3.providers.rpc import HTTPProvider
from web3.middleware import ExtraDataToPOAMiddleware
from datetime import datetime
import json
import os
import pandas as pd
import time


def connect_to(chain):
    if chain == 'source':
        api_url = "https://api.avax-test.network/ext/bc/C/rpc"

    if chain == 'destination':
        api_url = "https://data-seed-prebsc-1-s1.binance.org:8545/"

    if chain in ['source', 'destination']:
        w3 = Web3(Web3.HTTPProvider(api_url))
        w3.middleware_onion.inject(
            ExtraDataToPOAMiddleware, layer=0
        )

    return w3


def get_contract_info(chain, contract_info):
    """
    Load the contract_info file into a dictionary.
    """
    try:
        with open(contract_info, 'r') as f:
            contracts = json.load(f)
    except Exception as e:
        print(f"Failed to read contract info\n{e}")
        return 0

    return contracts[chain]


def scan_blocks(chain, contract_info="contract_info.json"):
    """
    Scan the last five blocks.

    Deposit on source: call wrap on destination.
    Unwrap on destination: call withdraw on source.
    """

    # Validate the chain.
    if chain not in ['source', 'destination']:
        print(f"Invalid chain: {chain}")
        return 0

    # Connect to both blockchains.
    other = "destination" if chain == "source" else "source"

    w3 = connect_to(chain)
    target_w3 = connect_to(other)

    # Load contract information.
    info = get_contract_info(chain, contract_info)
    target_info = get_contract_info(other, contract_info)

    contract = w3.eth.contract(
        address=Web3.to_checksum_address(info["address"]),
        abi=info["abi"]
    )

    target = target_w3.eth.contract(
        address=Web3.to_checksum_address(target_info["address"]),
        abi=target_info["abi"]
    )

    # Determine which event to look for.
    latest = w3.eth.block_number

    if chain == "source":
        event = contract.events.Deposit
    else:
        event = contract.events.Unwrap

    # Store all events found.
    logs = []

    # Scan the last five blocks individually.
    for block in range(max(0, latest - 4), latest + 1):

        # Retry each request up to three times.
        for attempt in range(3):
            try:
                block_logs = event().get_logs(
                    from_block=block,
                    to_block=block
                )

                logs.extend(block_logs)
                break

            except Exception as e:
                if attempt == 2:
                    raise

                time.sleep(2)

    # Stop only after checking all five blocks.
    if not logs:
        return

    # Load the authorized warden account.
    account = target_w3.eth.account.from_key(
        os.environ["BRIDGE_PRIVATE_KEY"]
    )

    # Process every event found.
    for log in logs:
        args = log["args"]

        if chain == "source":
            action = target.functions.wrap(
                args["token"],
                args["recipient"],
                args["amount"]
            )

        else:
            action = target.functions.withdraw(
                args["underlying_token"],
                args["to"],
                args["amount"]
            )

        # Build the transaction.
        tx = action.build_transaction({
            "from": account.address,
            "nonce": target_w3.eth.get_transaction_count(
                account.address, "pending"
            ),
            "chainId": target_w3.eth.chain_id,
            "gasPrice": target_w3.eth.gas_price,
        })

        # Sign the transaction.
        signed = account.sign_transaction(tx)

        # Send the transaction.
        tx_hash = target_w3.eth.send_raw_transaction(
            signed.raw_transaction
        )

        # Wait for confirmation.
        receipt = target_w3.eth.wait_for_transaction_receipt(
            tx_hash
        )

        # Check whether the transaction succeeded.
        if receipt["status"] != 1:
            raise RuntimeError(
                f"Bridge transaction failed: {tx_hash.hex()}"
            )

        print(f"Relayed {chain} event: {tx_hash.hex()}")
