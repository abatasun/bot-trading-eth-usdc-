"""Quick test: verify CDP connection and wallet creation."""
import asyncio
from dotenv import load_dotenv
load_dotenv()

from cdp import CdpClient

async def main():
    client = CdpClient()
    print("✅ CDP Client connected!")
    
    account = await client.evm.create_account()
    print(f"✅ Wallet created on Base Sepolia!")
    print(f"   Address: {account.address}")
    print()
    print("CDP setup is working. You can now run MCP mode:")
    print("   set EXECUTION_MODE=mcp")
    print("   python -m src.mcp_agent.main")

asyncio.run(main())
