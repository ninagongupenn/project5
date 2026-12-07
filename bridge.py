
from web3 import Web3
from web3.providers.rpc import HTTPProvider
from web3.middleware import ExtraDataToPOAMiddleware
from datetime import datetime
import json
import os
import pandas as pd
import time


def connect_to(chain):
    """
    Connect to the requested blockchain.
    Source is Avalanche and destination is BNB.
    """

    if chain == 'source':
        api_url = "https://api.avax-test.network/ext/bc/C/rpc"

    if chain == 'destination':
        api_url = "https://bsc-testnet-rpc.publicnode.com"

    if chain in ['source', 'destination']:
        w3 = Web3(Web3.HTTPProvider(api_url))

        w3.middleware_onion.inject(
            ExtraDataToPOAMiddleware, layer=0
        )

    return w3


def get_contract_info(chain, contract_info):
    """
    Load the contract address and ABI from
    contract_info.json.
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
    Scan recent blocks for bridge events.

    If a Deposit event is found on Avalanche,
    call wrap on BNB.

    If an Unwrap event is found on BNB,
    call withdraw on Avalanche.
    """

    # Validate the requested chain.
    if chain not in ['source', 'destination']:
        print(f"Invalid chain: {chain}")
        return 0

    # Determine the opposite blockchain.
    other = "destination" if chain == "source" else "source"

    # Connect to both blockchains.
    w3 = connect_to(chain)
    target_w3 = connect_to(other)

    # Load contract information.
    info = get_contract_info(chain, contract_info)
    target_info = get_contract_info(other, contract_info)

    # Create the contract being scanned.
    contract = w3.eth.contract(
        address=Web3.to_checksum_address(info["address"]),
        abi=info["abi"]
    )

    # Create the contract receiving the transaction.
    target = target_w3.eth.contract(
        address=Web3.to_checksum_address(target_info["address"]),
        abi=target_info["abi"]
    )

    # Get the latest block number.
    latest = w3.eth.block_number

    # Determine which event to search for.
    if chain == "source":
        event = contract.events.Deposit
    else:
        event = contract.events.Unwrap

    # Store all events found.
    logs = []

    # Temporarily scan 20 blocks for debugging.
    start_block = max(0, latest - 19)

    print(f"Scanning {chain}: blocks {start_block} to {latest}")

    # Scan each block individually.
    for block in range(start_block, latest + 1):

        # Retry each RPC request up to three times.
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

    # Display the number of events found.
    print(f"Found {len(logs)} events")

    # Stop if no events were found.
    if not logs:
        return

    # Load the authorized warden account.
    account = target_w3.eth.account.from_key(
        os.environ["BRIDGE_PRIVATE_KEY"]
    )

    # Get the starting nonce once.
    nonce = target_w3.eth.get_transaction_count(
        account.address, "pending"
    )

    # Process every event found.
    for log in logs:

        args = log["args"]

        # Deposit on Avalanche means wrap on BNB.
        if chain == "source":

            action = target.functions.wrap(
                args["token"],
                args["recipient"],
                args["amount"]
            )

        # Unwrap on BNB means withdraw on Avalanche.
        else:

            action = target.functions.withdraw(
                args["underlying_token"],
                args["to"],
                args["amount"]
            )

        # Build the transaction using the current nonce.
        tx = action.build_transaction({
            "from": account.address,
            "nonce": nonce,
            "chainId": target_w3.eth.chain_id,
            "gasPrice": target_w3.eth.gas_price,
        })

        # Sign the transaction with the private key.
        signed = account.sign_transaction(tx)

        # Broadcast the transaction.
        tx_hash = target_w3.eth.send_raw_transaction(
            signed.raw_transaction
        )

        # Wait for transaction confirmation.
        receipt = target_w3.eth.wait_for_transaction_receipt(
            tx_hash
        )

        # Check whether the transaction succeeded.
        if receipt["status"] != 1:

            raise RuntimeError(
                f"Bridge transaction failed: {tx_hash.hex()}"
            )

        # Display the successful transaction.
        print(f"Relayed {chain} event: {tx_hash.hex()}")

        # Increase the nonce for the next transaction.
        nonce += 1
